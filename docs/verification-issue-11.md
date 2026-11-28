# Issue #11 검증 기록 — 내보내기 SRT·WebVTT·TXT·JSON

- 검증 시각: 2026-11-28
- 환경: macOS arm64, Python 3.11.15, faster-whisper 1.2.1(base, cpu), ffmpeg 8
- 샘플: `/tmp/two-speaker.wav` — 두 사람이 번갈아 말하는 6발화(약 25초)

## 검증 항목과 결과

| AC | 내용 | 결과 |
|---|---|---|
| AC-1 | 4형식의 확장자·MIME이 맞는다 | 통과 (srt·vtt·txt·json 모두 200, Content-Type 일치) |
| AC-2 | SRT가 재생기에 로드되고 항목 수가 원본과 같다 | 통과 (ffmpeg 파싱 exit 0, 6/6) |
| AC-3 | 타임스탬프 표기가 형식 규칙과 맞는다 | 통과 (골든 파일 바이트 일치, 같은 입력 2회 동일) |
| AC-4 | 화자 라벨 표현이 형식별로 맞다 | 통과 (SRT·VTT·TXT 접두, JSON `speaker`·`speaker_name`) |

## AC-1 형식·MIME

실제 엔진으로 전사한 작업에 네 형식을 요청한 결과:

| `fmt` | 상태 | Content-Type | 파일명 |
|---|---|---|---|
| `srt` | 200 | `application/x-subrip` | `transcript-<id>.srt` |
| `vtt` | 200 | `text/vtt; charset=utf-8` | `transcript-<id>.vtt` |
| `txt` | 200 | `text/plain; charset=utf-8` | `transcript-<id>.txt` |
| `json` | 200 | `application/json; charset=utf-8` | `transcript-<id>.json` |

지원하지 않는 형식(`docx`)은 `415`, 없는 작업은 `404`, 아직 진행 중이면 `409`다.

## AC-2 재생기 로드

내려받은 파일을 ffmpeg의 자막 파서로 다시 읽혀 SRT로 변환했다(재생기와 같은 파서 계열).

```
원본 세그먼트 6
srt: ffmpeg exit=0 항목=6 stderr=''
vtt: ffmpeg exit=0 항목=6 stderr=''
```

항목 수가 원본과 같고 경고·오류가 없다. 실제 출력(SRT):

```
1
00:00:00,032 --> 00:00:02,140
화자1: Hello, today's video is about to start.

2
00:00:03,360 --> 00:00:05,300
화자2: Yes, I will share the document first.
```

## AC-3 타임코드·결정성

- SRT는 `HH:MM:SS,mmm`(쉼표), VTT는 `HH:MM:SS.mmm`(점)이고 VTT는 `WEBVTT` 헤더로 시작한다.
  정규식으로 센 타임코드 줄: SRT 6개, VTT 6개 — 두 형식 모두 규칙에 맞았다.
- 시각은 밀리초에서 한 번만 반올림한다. `59.999 → 00:00:59,999`, `9.05 → 00:00:09,050`,
  음수는 `00:00:00,000`, 끝이 시작보다 앞서면 시작으로 맞춘다.
- 같은 작업을 두 번 내보내면 **바이트가 같다**(`X-Content-SHA256` 헤더도 같다).
  골든 파일(`tests/golden/sample.{srt,vtt,txt}`)과의 비교도 차이 0이다.

## AC-4 화자 라벨

- SRT·VTT·TXT는 `화자1: …` 접두를 붙이고, 라벨을 바꾸면 바뀐 이름이 나온다.
- JSON은 세그먼트마다 `speaker`(코드)와 `speaker_name`(표시 이름)을 함께 넣고
  `speakers`·`words`·`language`·`transcript`를 담는다. 키는 정렬해 같은 입력이면 같은 바이트다.

라벨 변경 반영 실측:

```
PATCH /jobs/{id}/speakers {"labels": {"화자1": "김민수"}} → 200
내보내기 전: 화자1: Hello, today's video is about to start.
내보내기 후: 김민수: Hello, today's video is about to start.
(화자2는 그대로)
```

### 검증 중 고친 결함

1. **라벨 변경이 422** — `PATCH /jobs/{id}/speakers`가 본문을 맨 dict로 받아, 문서에 적힌
   `{"labels": {...}}` 형태를 보내면 거부됐다. 본문을 `SpeakerLabelsRequest`(`labels` 필수)로
   바꿔 문서·구현을 맞췄다. 맨 dict를 보내면 422와 함께 `labels`가 빠졌다고 알려 준다.
2. **빈 자막 파일** — 엔진이 단어 시각을 못 주면 세그먼트가 비어 빈 파일이 나갔다. 이때는
   전사문 전체를 한 항목으로 만들어 내보낸다(파일 길이를 끝 시각으로).
3. **VTT 빈 입력** — 항목이 없을 때 `WEBVTT\n\n`을 준다(규격상 헤더 블록을 빈 줄로 닫는다).
4. **반올림 경계** — `59.999`가 `00:01:00,000`으로 넘어가도록 밀리초 반올림을 한 번만 한다
   (처음 테스트 기대값이 틀렸다).

## 로컬·무료

내보내기는 표준 라이브러리(`json`)와 문자열 처리만 쓴다. 외부 연결·유료 API 없음.

## 회귀 테스트

```
122 passed
```

`tests/test_export.py`가 AC-1(형식·MIME·파일명)·AC-2(항목 수·구조)·AC-3(시각 형식·골든 파일
바이트 일치·결정성)·AC-4(라벨 포함·이름 변경 반영·JSON 필드)를 검사한다.

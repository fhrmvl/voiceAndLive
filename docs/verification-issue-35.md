# Issue #35 검증 — 비보안 출처 안내·로컬 HTTPS 기동

- 이슈: [#35](https://gitlab.com/.../-/issues/35) `[Bug] ui: 다른 기기에서 마이크가 안 열린다`
- 브랜치: `feature/GH-35-local-https`
- 기준: `main` `290183b`

## 무엇을 고쳤나

1. **UI 비보안 출처 감지**(`src/voicetotext/web/live.html`)
   `startMic()`이 `navigator.mediaDevices.getUserMedia`를 부르기 **전에**
   `window.isSecureContext`를 본다. 거짓이면 마이크를 열지 않고 상태줄에
   이유(보안 출처 아님)와 해결책(`https://<호스트>:<포트>`)을 적는다.
   예전에는 Android Chrome에서 `마이크 권한이 없습니다: TypeError`만 떴다.

2. **로컬 HTTPS 기동**(`src/voicetotext/config.py`, `tls.py`, `main.py`, `__main__.py`)
   `VT_TLS_CERT`·`VT_TLS_KEY`를 **둘 다** 주면 uvicorn `ssl_certfile`/`ssl_keyfile`로
   HTTPS, 비우면 지금처럼 HTTP. `VT_HOST`·`VT_PORT`로 주소를 넓힌다(기본
   `127.0.0.1:8000`).

3. **경로 오류 시 분명한 실패**(`tls.py`)
   한쪽만 줬을 때, 파일이 없을 때, 인증서·키가 다른 쌍일 때 각각
   `TLSConfigError`를 던진다. `python -m voicetotext`는 traceback 대신
   `voicetotext: …` 한 줄을 stderr에 남기고 종료코드 2로 멈춘다.

4. `.certs/`를 `.gitignore`에 둔다(키를 저장소에 넣지 않는다).

## 수용 기준별 결과

| AC | 내용 | 검증 | 결과 |
| --- | --- | --- | --- |
| AC-1 | 비보안 출처에서 getUserMedia 없이 안내 | `tests/test_live_ui.py::test_live_page_warns_on_insecure_origin` + Playwright 실측 | 통과 |
| AC-2 | 인증서를 주면 HTTPS, 없으면 HTTP | `tests/test_tls.py`(4건) + HTTPS 실측 | 통과 |
| AC-3 | 경로 오류 시 기동 중단 | `tests/test_tls.py`(3건, 하위 프로세스 포함) | 통과 |
| AC-4 | 기존 테스트·전체 스위트 | `python -m pytest tests/ -q` | **479 passed** |

### 실측 1 — 브라우저 두 출처 비교(Playwright Chromium)

`getUserMedia`를 세는 가짜 함수로 대치하고 `#mic`을 눌렀다.

```
{"url": "http://192.168.45.18:8001/live", "isSecureContext": false, "gumCalls": 0,
 "status": "마이크를 열 수 없습니다 — 이 주소는 보안 출처가 아니라 마이크를 열 수 없습니다.
            https://192.168.45.18:<포트> 로 접속하거나, PC에서 https://localhost 로 접속하세요."}
{"url": "https://192.168.45.18:8443/live", "isSecureContext": true, "gumCalls": 1,
 "status": "마이크 권한이 없습니다: TypeError"}
```

- 비보안 출처: `getUserMedia` **0회**, 안내 문구 표시 → AC-1 충족.
- HTTPS 출처: `getUserMedia` **1회** 호출(가짜 함수가 거절하도록 만들어 둔 것이라
  그 뒤 문구는 권한 거절이다). 보안 출처에서 마이크가 실제로 열리는 경로가
  유지됨을 확인.

### 실측 2 — HTTPS 기동

```
$ VT_TLS_CERT=.certs/cert.pem VT_TLS_KEY=.certs/key.pem VT_HOST=0.0.0.0 VT_PORT=8443 \
      .venv/bin/python -m voicetotext
INFO:     Uvicorn running on https://0.0.0.0:8443 ...

$ curl -sk -o /dev/null -w "%{http_code}" https://127.0.0.1:8443/live      → 200
$ curl -sk -o /dev/null -w "%{http_code}" https://127.0.0.1:8443/health    → 200
$ curl -sk -o /dev/null -w "%{http_code}" https://192.168.45.18:8443/live  → 200
```

### 실측 3 — 잘못된 인증서 경로

```
$ VT_TLS_CERT=/tmp/missing.pem VT_TLS_KEY=/tmp/missing.key python -m voicetotext
voicetotext: VT_TLS_CERT 파일을 찾을 수 없습니다: /tmp/missing.pem
  (인증서·키 경로를 확인하거나, HTTP로 뜨려면 두 변수를 모두 비우세요).
$ echo $?
2
```

traceback 없이 한 줄로 멈춘다 → AC-3 충족.

## 한계·알려진 것

- **자체 서명 인증서라 브라우저 경고가 뜬다.** 폰에서 "고급 → 계속"으로 넘어가야
  한다. `mkcert -install`은 관리자 권한(sudo)이 필요해 이번 범위에서 자동화하지
  않았다(문서 안내만). 신뢰받는 인증서를 쓰려면 사용자가 직접 한 번 실행한다.
- **인증서 발급 자동화는 범위 밖**이다. `openssl req -x509` 한 줄은 아래에 적어 둔다.
- 외부 터널(ngrok·cloudflared)은 무료·로컬 원칙에 따라 넣지 않았다.
- HTTPS는 uvicorn의 ssl 옵션이 처리한다. HTTP/2·HSTS 같은 추가 설정은 없다.

## 사용법

```bash
# 1) 자체 서명 인증서(한 번만). .certs/는 .gitignore에 있다.
mkdir -p .certs && openssl req -x509 -newkey rsa:2048 -nodes \
  -keyout .certs/key.pem -out .certs/cert.pem -days 365 -subj "/CN=192.168.45.18"

# 2) 같은 Wi-Fi의 폰에서 접속할 수 있게 넓혀 HTTPS로 기동
VT_TLS_CERT=.certs/cert.pem VT_TLS_KEY=.certs/key.pem \
VT_HOST=0.0.0.0 VT_PORT=8443 python -m voicetotext
# 폰: https://192.168.45.18:8443/live  (경고 → 고급 → 계속)
```

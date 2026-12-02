# Issue #42 검증 — 폰 접속 : 인증서 내려받기(/cert)와 안내(/cert-help)

- 브랜치: `feature/GH-42-cert-download`
- 기준: `develop`(main `ad04a35`)
- 계기: "연결이 안된다고 하는데??? 아이폰 모바일에서 열어본거야"

## 원인 (두 개)

### 1. 서버가 `127.0.0.1`에만 바인딩

```
$ lsof -iTCP:8443 -sTCP:LISTEN -n -P
Python 82420 ... TCP 127.0.0.1:8443 (LISTEN)     ← 폰에서는 닿지 않는다
```

서버를 띄울 때 `HOST=0.0.0.0`을 넘겼는데 설정은 **`VT_HOST`**를 읽는다
(`config.py:219`). 그래서 값이 무시되고 기본값 `127.0.0.1`로 떴다.

```
$ VT_HOST=0.0.0.0 VT_PORT=8443 ... python -m voicetotext
$ lsof -iTCP:8443 -sTCP:LISTEN
Python 88249 ... TCP *:8443 (LISTEN)             ← 모두 받는다
```

이건 코드 결함이 아니라 **띄우는 쪽 실수**다. 다만 같은 실수를 반복하지 않도록
아래 문서에 남긴다.

### 2. iOS는 신뢰되지 않은 자체 서명 인증서에서 마이크를 막는다

자체 서명 인증서라 Safari가 경고를 띄우고, "고급 → 계속"으로 페이지를 열어도
`getUserMedia`가 `NotAllowedError`로 거부된다. 폰에는 Mac의 인증서가 없으니
**설치·신뢰 절차**가 필요했는데, 인증서를 폰으로 옮길 경로가 없었다.

Mac 쪽은 문제가 아니었다 (같은 시점 확인) :

```
방화벽: Firewall is disabled / stealth mode off
네트워크: en1(Wi-Fi) 192.168.45.18/24 — 폰과 같은 대역
TLS: TLSv1.3, 인증서 SAN = 192.168.45.18, 127.0.0.1, localhost
LAN: /health 200, /live 200
```

## 고친 것

`src/voicetotext/api.py`

- `GET /cert` : 설정된 `VT_TLS_CERT` 파일을 `application/x-x509-ca-cert`로
  내려준다. iOS·Android가 설치 화면을 띄우는 MIME이다.
  **개인 키는 내려주지 않는다** — 인증서는 공개 정보지만 키는 아니다.
  HTTPS가 아니면(내려줄 인증서가 없으면) 404로 분명히 말한다.
- `GET /cert-help` : iPhone·Android 설치·신뢰 절차를 화면으로 안내한다.
  iPhone은 **설정 → 일반 → 정보 → 인증서 신뢰 설정**을 켜야 한다는 단계까지
  짚어 준다(이 단계를 빼면 계속 신뢰되지 않는다).

## 검증

### 단위 테스트 (4개 추가)

```
$ .venv/bin/python -m pytest tests/test_tls.py -q
11 passed
```

| 테스트 | 확인 |
|---|---|
| `test_cert_route_serves_certificate` | 200, 인증서 MIME, `BEGIN CERTIFICATE`, 파일명 |
| `test_cert_route_does_not_leak_private_key` | 본문에 `PRIVATE KEY` 없음 |
| `test_cert_route_404_without_https` | HTTP 기동 시 404 + 안내 문구 |
| `test_cert_help_explains_iphone_steps` | `/cert`·VPN 및 기기 관리·인증서 신뢰 설정·CA 인증서 |

### 전체 스위트

```
$ .venv/bin/python -m pytest tests/ -q
523 passed
```

### LAN 실측 (서버를 `VT_HOST=0.0.0.0`으로 기동 후)

```
$ curl -sk -o /dev/null -w "%{http_code} %{content_type}" https://192.168.45.18:8443/cert
200 application/x-x509-ca-cert
$ curl -sk -o /dev/null -w "%{http_code}" https://192.168.45.18:8443/cert-help
200
$ curl -sk -o /dev/null -w "%{http_code}" https://192.168.45.18:8443/live
200
```

## 폰에서 하는 절차 (사용자 확인 필요)

1. `https://192.168.45.18:8443/cert` → "이 프로파일을 다운로드하겠습니까?" 허용
2. 설정 → 일반 → VPN 및 기기 관리 → 다운로드된 프로파일 → 설치
3. 설정 → 일반 → 정보 → 인증서 신뢰 설정 → `192.168.45.18` **켬**
4. `https://192.168.45.18:8443/live` → 마이크 허용

## 한계

- **iPhone 실기기 확인은 아직이다.** 이 문서의 검증은 라우트가 계약대로
  동작한다는 것(LAN에서 200·MIME)까지이고, iOS가 설치·신뢰 후 마이크를
  실제로 여는지는 폰에서 확인해야 한다.
- 인증서 유효기간은 2029-03-05까지다. 만료되면 다시 받아 신뢰해야 한다.
- 인증서를 신뢰하면 그 서버(이 Mac)의 자체 서명 인증서를 폰이 믿는다.
  개인 Wi-Fi에서만 쓰는 전제이고, 공용 네트워크에서는 하지 않는다.
- 서버를 띄울 때 반드시 `VT_HOST=0.0.0.0`을 준다. `HOST`는 무시된다.

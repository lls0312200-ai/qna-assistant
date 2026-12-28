# 문의데스크 · MORU 개발 인수인계

기준일 2026-11-30

## 1. 시작할 곳

| 대상 | 주소 |
| --- | --- |
| GitHub 저장소 | [lls0312200-ai/qna-assistant](https://github.com/lls0312200-ai/qna-assistant) |
| 최신 통합 소스 | [dev 브랜치](https://github.com/lls0312200-ai/qna-assistant/tree/dev) |
| 운영 문의데스크 | [qna-assistant.vercel.app](https://qna-assistant.vercel.app/) |
| 운영 관리자 | [관리자 로그인](https://qna-assistant.vercel.app/admin) |
| 고객용 MORU 쇼핑몰 | [협곡 아이템 상점](https://qna-assistant.vercel.app/shop) · [FAQ](https://qna-assistant.vercel.app/shop#faq) |

다른 Windows PC에서 Git, Python 3.12, Node.js를 준비한 뒤 PowerShell에서 실행한다.

```powershell
git clone --branch dev https://github.com/lls0312200-ai/qna-assistant.git
cd qna-assistant
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r vercel-service/requirements.txt
```

기존 복제본은 변경 사항을 먼저 보관하고 `git switch dev`, `git pull --ff-only origin dev`로 갱신한다. 팀 작업은 `dev`에서 작업 브랜치를 만들어 PR을 올린다. GitHub의 기본 브랜치 `master`는 소유자가 검토한 뒤 반영한다. 2026-11-30 현재 GitHub에서 이 방침을 강제하는 브랜치 보호 규칙은 확인되지 않았다.

API 고객사 가입과 키 발급은 `/developers`, 고객사별 한도와 월 AI 예산 설정은 문의데스크 관리자 전용 `/admin/workspaces`에서 한다. 신규 고객사는 빈 FAQ 목록과 AI 예산 0원으로 시작한다. [연동 가이드](vercel-service/README.md)에서 `POST /v1/drafts` 호출과 응답 처리, 데이터 저장 방법을 확인할 수 있다.

고객사별 품질 평가는 `/developers#quality`, 요금제는 `/developers/plans`, 외부 개발자 문서는 `/developers/docs`, 명세 파일은 `/v1/openapi.json`에 있다. 토스페이먼츠는 기본적으로 꺼져 있다. 유료 운영 전에는 [결제 설정과 검증 절차](vercel-service/README.md)를 확인한다.

## 2. 무슨 서비스인가

문의데스크는 같은 질문을 반복해서 처리하는 운영자와 CS 담당자를 위한 웹 서비스다. 기존 Q&A와 운영 중 쌓인 답변을 승인된 지식으로 모아 새로운 문의의 근거로 사용한다. MORU는 실제 고객사 사이트 대신 팀이 직접 만든 모의 고객 사이트로, 고객 관점에서 상품을 보고 문의를 접수한다. 서비스는 OpenAI API 키를 기반으로 동작한다. 웹 운영을 검증한 뒤 모바일 앱의 범위를 결정한다.

1. 고객이 MORU에서 상품과 FAQ를 찾아보고, 해결되지 않으면 문의를 등록한다. 접수 후 본인만 보관하는 확인 링크로 답변을 확인한다. 확인 화면에는 문의 원문·접수 시각·답변 시각이 나오고, **내 문의 내역**에는 그 브라우저에서 접수하거나 열어 본 문의(최대 20건)가 답변 상태와 함께 표시된다. 목록은 브라우저 저장소에만 남는다. 고객이 내역이나 확인 화면에서 **문의 삭제**를 누르면 확인 링크로 서버의 문의도 지워져 문의데스크의 목록·초안·대기 알림에서 사라지고, 감사 로그에 `customer.inquiry_deleted`가 남는다. 관리자가 이미 승인한 답변 지식은 남고, 승인 전 지식 후보는 함께 지워진다.
2. 문의데스크에서 CS가 새 문의를 열고 **AI로 근거 고르고 초안 만들기**를 누른다. 제목·본문과 정확히 맞는 유효한 승인 FAQ가 있으면 그 답변을 초안으로 가져온다. 다른 문장의 질문은 OpenAI가 검색된 승인 지식 중에서 근거를 고르고, 근거마다 고른 이유를 함께 돌려준다. 맞는 근거가 없으면 초안을 보류하고 그 이유를 문의 상태에 남긴다. 저장한 근거가 바뀌면 경고가 표시되며, 담당자는 AI로 근거를 다시 고른 뒤 초안을 저장할 수 있다.
3. CS가 근거와 답변 규칙을 확인하고 수정·게시한다. 고객 확인 링크에 게시 답변이 나타난다. 문의나 초안이 동시에 바뀌면 버전 검사로 이전 상태에서의 저장·게시를 막는다.
4. 게시한 답변을 선택해 지식 후보로 남기고, 관리자가 분류·조건·유효기간을 검토해 승인한다. 새 문의는 이 답변도 검색할 수 있다. 게시 이력에는 당시 근거와 버전이 남는다.
5. 대시보드의 **운영 지표**는 MORU 고객 문의의 답변 완료율, 평균 첫 답변 시간, 승인 지식을 근거로 남긴 답변 비율, FAQ 자동 답변 수와 답변에서 만든 지식 후보 수를 보여 준다. 게시 시각은 답변 확정 시점이다.
6. **질문 유형별 정확도 평가**(운영 설정 → 자동 답변)는 같은 질문 50건(FAQ 원문), 말만 바꾼 질문 20건, 근거 없는 질문 10건, 다른 게임 모드 문의 10건을 실제 OpenAI 경로로 평가한다. 사례는 `vercel-service/data/moru-eval.json`에 있는 팀 작성 합성 문장이다. 같은 질문은 그 FAQ를 그대로 적용해야, 말만 바꾼 질문은 정답 FAQ를 인용해야, 근거 없는 질문과 다른 모드 문의는 보류하거나 담당자 판단을 요청해야 통과한다(협곡 기준임을 안내하는 LOL46만 인용한 답은 허용). 초안 저장·게시는 하지 않고, AI 호출은 약 40회를 두 건씩 나눠 실행한다. 지식·규칙·모델이 바뀌면 결과에 다시 평가 필요가 표시된다. 같은 질문 전부 통과, 단정 답변 0건, 오류 0건이면 정확 일치 자동 게시 조건 충족으로 표시한다.
7. **새 문의 메일 알림**(운영 설정 → 이메일)은 자동 게시되지 않은 고객 문의가 접수되면 응답 후 바로 담당자에게 메일을 보낸다. 메일에는 문의 번호·분류·접수 시각·바로 가기 링크만 넣고 고객 원문은 넣지 않는다. 수신자는 쉼표로 최대 5명, 실패하면 1·5·15분 간격으로 최대 4회 재시도하며 **알림 기록 → 대기 알림 지금 보내기**와 매일 예약 작업에서도 처리한다. 이미 답변한 문의와 24시간이 지난 알림은 보내지 않는다. Gmail은 2단계 인증 후 앱 비밀번호, smtp.gmail.com, 포트 587을 쓴다.
8. 관리자는 사용자·답변 규칙·AI·알림·연동을 관리한다. 운영 MORU의 자동 게시를 켜려면 정확히 일치하는 질문, 자동 사용을 허용한 유효한 FAQ, 답변 규칙 통과가 필요하다. 현재 운영에서는 자동 게시가 꺼져 있으며, 일치하지 않는 문의는 검토 대기로 접수된다.

현재 MORU는 롤 26.23 패치 소환사의 협곡에 맞췄다. 탑·정글·미드·원딜·서포터별 완성 아이템 상위 3개와 장화 16종을 보여 준다. 중복 아이템을 합쳐 전체 카탈로그는 30종이다. 장화는 구매품 8종과 미드 퀘스트·룬 보상 8종으로 표시한다. 골드 가격, 조합 재료, 검색, 포지션 필터, 빌드 합계를 제공한다. 구매는 게임 안에서 이루어진다. FAQ 50쌍은 공개 화면과 운영 지식 자료에서 함께 사용한다. [라이엇 26.23 패치 노트](https://www.leagueoflegends.com/ko-kr/news/game-updates/league-of-legends-patch-26-23-notes/) · [LoLalytics 구매 표본 기준](https://lolalytics.com/lol/tierlist/?patch=16.23)

## 3. 어느 코드를 수정할까

| 환경 | 코드와 데이터 |
| --- | --- |
| **운영과 같은 버전** | `vercel-service/` · FastAPI, HTML/CSS/JS, Vercel, Neon PostgreSQL. 운영 UI와 MORU 수정은 여기서 시작한다. |
| 고객 화면과 FAQ | `vercel-service/static/customer.*`, `customer-data.json`, `customer_portal.py`. 카탈로그와 FAQ의 원본은 `customer-data.json`이다. |
| 업무 화면과 처리 | `static/app.js`, `static/workspace.js`, `app.py`, `engine.py`, `moru_workflow.py`, `rag.py`, `admin_routes.py`의 `vercel-service/` 버전. 공개 문의 접수와 고객 조회, 근거 검색, 답변 게시, 권한 검사를 이 폴더에서 확인한다. |
| 운영 연결 | `vercel-service/server.py`, `postgres_store.py`, `vercel.json`, `cafe24.py`. 운영 DB 백업과 복구는 Neon에서 관리한다. |
| 독립 사이트 연동 시험 | 루트의 `run.py`, `app.py`, `mock_shop/`, `shop_connector.py`, `onboarding.py`, `data/`. SQLite와 모의 OAuth·HTTP·서명 웹훅을 사용하는 기존 의류 쇼핑몰 자료다. |
| 브라우저 체험판 | `vercel-demo/build.py`, `demo.js`, `check.mjs`. 기존 로컬 자료를 정적 페이지로 빌드하며 입력 내용은 해당 브라우저에 저장된다. |

## 4. 새 PC에서 실행하고 테스트하기

### 운영 버전의 로컬 사본

아래 명령은 새 SQLite 작업 폴더로 운영 UI를 실행한다. 배포용 PostgreSQL과 비밀값은 필요 없다.

```powershell
# 저장소 루트에서 실행
$env:QNA_DATA_DIR = Join-Path (Get-Location).Path '.runtime\hosted-local'
Push-Location vercel-service
..\.venv\Scripts\python.exe -m uvicorn app:create_app --factory --host 127.0.0.1 --port 8781
# 종료 후 Pop-Location
```

[로컬 문의데스크](http://127.0.0.1:8781/)에서 첫 테스트 관리자 계정을 만든다. **운영 설정 → 자동 답변**에서 말투와 예외 처리 기준을 저장한 뒤, **지식 자료 → MORU 패치 FAQ 등록**을 눌러 50쌍을 활성화한다. [로컬 상점](http://127.0.0.1:8781/shop)에서 문의를 등록하고 **문의함 → AI로 근거 고르고 초안 만들기 → 고객에게 답변 게시**를 실행한 뒤 고객 확인 링크나 **내 문의 내역**을 새로고침한다. FAQ의 질문을 제목과 본문에 그대로 쓰면 승인 근거로 초안을 검증할 수 있다. 말을 바꾼 질문의 초안과 질문 유형별 평가에는 OpenAI 키가 필요하다.

독립 쇼핑몰 연동 시험은 루트에서 `.\start.bat --init-admin`을 최초 한 번 실행하고, 별도 PowerShell 창에서 `.\start.bat`과 `.\start-shop.bat`을 각각 실행한다. 문의데스크는 8765, 의류 쇼핑몰 모의 서버는 8766 포트다. 설치 경로와 장애 시험은 [로컬 MORU 실행 안내](MOCK_SHOP.md)를 따른다.

### 회귀 테스트

GitHub Actions의 `tests` 워크플로(`.github/workflows/tests.yml`)가 `dev`·`master` 푸시와 PR마다 Windows에서 아래 검사를 실행한다. 로컬에서는 다음 명령으로 같은 검사를 실행한다.

```powershell
# 저장소 루트에서 실행
$rootTest = Join-Path (Get-Location).Path ('.pytest-local-' + [guid]::NewGuid().ToString('n'))
.\.venv\Scripts\python.exe -m pytest -q tests --basetemp $rootTest
Push-Location vercel-service
$hostedTest = Join-Path (Split-Path (Get-Location).Path) ('.pytest-hosted-' + [guid]::NewGuid().ToString('n'))
..\.venv\Scripts\python.exe -m pytest -q check_customer_portal.py check_workspaces.py check_commercial.py --basetemp $hostedTest
Pop-Location
.\.venv\Scripts\python.exe vercel-demo/build.py
node vercel-demo/check.mjs
```

## 5. 운영 배포와 키

- 실제 운영은 Vercel 프로젝트 `qna-assistant`와 Neon PostgreSQL을 사용한다. GitHub에 올리는 작업과 운영을 재배포하는 작업은 별개다.
- 필수 운영 환경 변수는 `DATABASE_URL`, `DATABASE_URL_UNPOOLED`, `QNA_MASTER_KEY`, `QNA_SETUP_TOKEN`, `CRON_SECRET`이다. 기존 DB를 쓰는 배포에는 기존 암호화 키가 필요하다. 운영 권한은 기존 Vercel·Neon 계정에서 받는다.
- 운영 `OPENAI_API_KEY`는 Vercel 비밀 환경 변수로 등록되어 있고 문의데스크는 환경 변수 키 사용이 켜져 있다. 로컬에서 새 키가 필요하면 그 PC의 `%LOCALAPPDATA%\QnaAssistant\openai.key`를 별도 보관하고 테스트 앱의 관리자 설정에서 키를 등록한다. 저장소에는 키 값이나 운영 DB를 넣지 않는다.
- 카페24는 `CAFE24_CLIENT_ID`, `CAFE24_CLIENT_SECRET`과 카페24 개발자센터의 HTTPS 콜백 `/api/cafe24/callback`이 필요하다. 관리자 OAuth 승인과 게시판 목록 조회가 구현돼 있다. 외부 문의 수집·답글 게시·웹훅은 후속 작업이다. [카페24 개발자센터](https://developers.cafe24.com/app/front/app/develop/oauth/put)
- 운영 반영은 `vercel-service/`에서 기존 Vercel 프로젝트에 연결하고 `npx vercel deploy --prod --skip-domain`으로 배포한 뒤, 검증한 배포를 `npx vercel promote <배포-URL>`로 기존 주소에 연결한다. 운영과 같은 DB를 사용하는 배포 후보에 접근하면 FAQ 초기화도 실행될 수 있다. PostgreSQL 마이그레이션을 바꿀 때는 별도 Neon DB에서 먼저 확인한다.
- 배포 직후 `/health`, `/shop`, `/static/customer-data.json`, 로그인, 문의 접수·조회와 근거 기반 초안을 확인한다. 운영에 문제가 생기면 Vercel에서 직전 정상 배포를 복구한다. 코드 롤백과 DB 복구는 각각 확인한다.

## 6. 다음에 할 일

1. **다른 PC에서 재현** · `dev` 복제 → 위 테스트 실행 → MORU 문의 접수부터 CS 게시와 고객 조회까지 한 번 완료.
2. **운영 안정화** · 별도 Neon 테스트 DB에서 마이그레이션·키 설정을 검증하고, 운영 Neon 백업·복구 연습과 오류 모니터링을 추가한다. 소유자만 `master`에 반영하도록 GitHub 보호 규칙도 확인한다.
3. **AI와 FAQ 품질** · 운영에서 질문 유형별 정확도 평가를 실행하고, 결과를 보고 정확 일치 자동 게시를 켤지 결정한다. 실패 사례는 FAQ 보강이나 답변 규칙 조정으로 반영하고, 실제 문의가 쌓이면 평가 사례를 늘린다.
4. **패치 갱신** · Riot Data Dragon으로 가격·재료·효과·획득 조건을 확인한 뒤 랭크 표본으로 포지션별 순위를 갱신한다. 새 패치의 `customer-data.json`과 FAQ를 함께 올리면 새 지식이 등록되고 이전 패치 자료는 비활성화된다. 같은 패치의 답변을 고칠 때는 공개 FAQ와 관리자 승인 지식 양쪽에 반영한다.
5. **외부 운영 연동** · 카페24 테스트 몰에서 OAuth와 게시판 조회를 확인한 뒤 대상 게시판의 문의 수집·답변 게시를 구현한다. 메일 알림은 운영 설정에 SMTP를 등록한 뒤 시험 메일과 실제 문의로 수신을 확인한다.

기존 사용자·문의·답변은 운영 Neon에 있다. GitHub에는 프로젝트 소스, 비식별 시연 자료, 설정 파일과 개발 문서를 관리한다. 로컬 SQLite·암호화 백업·API 키·실고객 데이터는 각 운영 환경에서 관리한다.

# 문의데스크 Vercel 운영 소스

운영 서비스의 실행, 설정, 테스트와 배포 방법은 [개발 인수인계](../HANDOFF.md)에 정리되어 있습니다. 운영 고객 포털은 [MORU 협곡 아이템 상점](https://qna-assistant.vercel.app/shop)입니다.

## 외부 사이트에서 답변 초안 요청

운영자가 서버 환경 변수 `QNA_DRAFT_API_KEY`에 긴 무작위 키를 설정하고, 호출하는 사이트의 서버에 같은 키를 보관합니다. Vercel에서는 **Settings → Environment Variables**에 등록한 뒤 배포합니다. 이 키는 우리 서비스 호출용입니다. OpenAI 연결은 문의데스크의 기존 설정을 사용합니다.

```powershell
$body = @{ question = '존야를 한 번 쓰면 사라지나요?'; category = '아이템' } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "$env:QNA_BASE_URL/v1/drafts" `
    -Headers @{ Authorization = "Bearer $env:QNA_DRAFT_API_KEY" } `
    -ContentType 'application/json; charset=utf-8' -Body $body
```

- `QNA_BASE_URL`에는 문의데스크 주소를 지정합니다. 예를 들어 로컬 서버는 `http://127.0.0.1:8781`입니다.
- `question`은 필수이고 `category`는 선택입니다. 성공 시 `draft`, `evidence`(FAQ ID·질문·출처·고른 이유), `review_note`가 반환됩니다. 근거가 부족하면 `status: "needs_review"`와 빈 근거 목록을 반환합니다.
- 외부 서버는 이 배포의 승인 지식과 답변 규칙을 사용합니다. 여러 고객사의 데이터를 분리할 때는 고객사별 환경으로 배포할 수 있습니다. 외부 키는 문의데스크 로그인이나 게시 권한을 부여하지 않습니다.
- MORU는 문의 접수 화면에서 같은 경로를 호출합니다. 접수 링크로 본인 문의만 요청하며, 공개 카탈로그와 일치하는 승인 FAQ만 근거 후보가 됩니다. 생성 결과는 고객의 화면에 검토 전 초안으로 표시됩니다.
- 호출 한도는 외부 키 시간당 60건, MORU 접수 링크 시간당 3건입니다. 답변 게시와 문의 시스템 연동은 호출하는 서비스의 기존 절차로 진행합니다.

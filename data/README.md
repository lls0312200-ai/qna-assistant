# MORU 시연 데이터

[실행 안내](../README.md)에 따라 Python 환경을 준비한 뒤 `start-shop.bat`을 실행하면 두 CSV를 MORU의 로컬 SQLite DB에 처음 한 번 적재한다.

| 파일 | 건수 | 내용과 출처 |
| --- | ---: | --- |
| `knowledge.csv` | 72 | 팀이 작성한 기존 정책 FAQ 52건과 공식 공개 안내를 참고해 MORU용으로 재작성한 FAQ 20건. `source_url`, 수집일, 적용 조건과 자동 사용 여부를 기록했다. |
| `demo_questions.csv` | 137 | 기존 가상 문의 113건과 추가 FAQ 체험용 문의 24건. 추가 문의의 ID는 `P001`~`P024`다. |

2026-11-22에 추가한 `K053`~`K072`는 세탁·건조·다림질, 실측·핏, 재입고·상품 누락, 불량 상담 준비와 결제 변경 문의를 다룬다. 아래 공식 안내를 참고해 질문과 답변을 새로 작성했다. 쇼핑몰별 금액·기간·회원 혜택은 추가 FAQ에 적용하지 않았다. 개별 주문·재고·불량 판단·결제 변경 항목의 `auto_ok`는 `N`이다.

| 참고한 공식 안내 | 반영한 FAQ |
| --- | --- |
| [유니클로 케어 라벨·세탁 안내](https://www.uniqlo.com/kr/ko/special-feature/sustainability/repair-your-lifewear/product-care-label) | K053~K058 |
| [유니클로 제품 사이즈 측정 안내](https://faq-kr.uniqlo.com/pkb_Home_UQ_KR?id=kA0Ie000000TO06&l=ko) | K059~K061 |
| [KKST FAQ](https://kkst2700.cafe24.com/page/faq.html) | K062~K065 |
| [자바나스 FAQ](https://www.zavanas.com/m/faq.html?page=2) | K066~K067 |
| [SSF SHOP 주문·결제 FAQ](https://www.ssfshop.com/public/helpdesk/faqList?searchAllCd=FAQ_ORD_PAY) | K068~K070 |
| [무신사 반품 접수 FAQ](https://www.musinsa.com/cs/faq?ids=101) | K071~K072 |

기존 MORU DB에 이번 추가분을 넣으려면 프로젝트 폴더에서 `.\.venv\Scripts\python.exe -m mock_shop.import_public_data`를 실행한다. 기존 질문·답변과 수정한 FAQ를 보존하며, 같은 ID의 자료는 중복 적재하지 않는다. 문의데스크에서는 MORU FAQ를 다시 가져오면 초안 근거에 반영된다. Vercel 데모는 기존 브라우저 데이터에 새 자료만 추가한다.

이전 로컬 시연에는 AI Hub [소상공인 고객 주문 질의-응답 텍스트](https://www.aihub.or.kr/aihubdata/data/view.do?currMenu=115&topMenu=100&aihubDataSe=data&dataSetSn=102) v1.4의 의류 검증용 고객 문의를 활용했다. [AI Hub 이용 안내](https://aihub.or.kr/aihubnews/faq/list.do?currMenu=146&topMenu=104)는 원본 및 단순 가공 데이터의 재배포를 제한한다. 따라서 원문이 담긴 `evaluation.csv`, AI Hub 원본·추출 파일과 수집한 쇼핑몰 페이지 원문은 로컬에 보관한다.

원래 평가 자료를 재현하려면 이용 승인받은 의류 검증 CSV를 `data/aihub/validation/의류_validation.csv`에, 팀의 로컬 라벨 표를 `data/aihub/labels.csv`에 둔다. `python scripts/sample_aihub_candidates.py`와 `python scripts/build_evaluation.py`를 차례로 실행하면 `data/evaluation.csv`가 생성된다. 이 파일과 `knowledge.csv`를 저장소 상위 폴더의 `data/`에 두면 기존 방식으로 새 DB를 초기화할 수 있다. 시연용 가상 문의에는 평가 정답이 포함되어 있지 않다.

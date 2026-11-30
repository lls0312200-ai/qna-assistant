import secrets
from contextlib import closing

from fastapi.testclient import TestClient

from app import create_app


def test_customer_receipt_from_submission_to_published_answer(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    with TestClient(app) as public, TestClient(app) as admin:
        receipt = {'X-Inquiry-Receipt': secrets.token_urlsafe(32)}
        payload = {'title': '배송 일정 문의', 'body': '출고 일정을 알려주세요.', 'category': '배송'}
        path = '/api/customer/inquiries'
        assert public.get('/api/questions').status_code == 401
        assert public.get(path).status_code == 400
        assert public.post(path, json=payload, headers={**receipt, 'Origin': 'https://other.example'}).status_code == 403
        for _ in range(2):
            assert public.post(path, json=payload, headers=receipt).status_code == 201
        assert not public.get(path, headers=receipt).json()['answered']
        assert public.get(path, headers={'X-Inquiry-Receipt': secrets.token_urlsafe(32)}).status_code == 404

        login = admin.post('/api/setup', json={'username': 'testadmin', 'password': 'temporary-test-password'})
        admin.headers['X-CSRF-Token'] = login.json()['csrf']
        assert admin.post('/api/settings', json={'reply_rules': {
            'tone': '정중한 말투', 'exception_policy': '담당자가 확인 후 안내합니다.',
        }}).status_code == 200
        rows = admin.get('/api/questions', params={'status': 'customer'}).json()
        assert len(rows) == 1
        ident, board_id = rows[0]['id'], rows[0]['external_id']
        assert admin.get(f'/api/questions/{ident}').json()['customer_received']
        assert all(str(row['id']) != board_id for row in admin.get('/api/demo').json())
        assert admin.patch(f'/api/demo/{board_id}', json={'answer': '우회 게시'}).status_code == 400
        assert not admin.post('/api/automation/run', json={'dry_run': True}).json()['results']

        answer = '출고 일정은 주문을 확인한 뒤 안내하겠습니다.'
        draft = admin.post(f'/api/questions/{ident}/draft', json={'expected_version': 1, 'draft': answer})
        assert draft.status_code == 200
        assert public.get(path, headers=receipt).json()['answer'] == ''
        sent = admin.post(f'/api/questions/{ident}/post', json={
            'expected_revision': draft.json()['draft_revision'], 'knowledge_candidate': True,
        })
        assert sent.status_code == 200, sent.text
        result = public.get(path, headers=receipt)
        assert result.headers['cache-control'] == 'no-store'
        assert result.json()['answer'] == answer
        assert any(row['status'] == 'candidate' for row in admin.get('/api/knowledge').json())
        assert admin.delete(f'/api/questions/{ident}').status_code == 200
        assert public.get(path, headers=receipt).status_code == 404
        for _ in range(9):
            assert public.post(path, json=payload, headers={'X-Inquiry-Receipt': secrets.token_urlsafe(32)}).status_code == 201
        assert public.post(path, json=payload, headers={'X-Inquiry-Receipt': secrets.token_urlsafe(32)}).status_code == 429


def test_moru_catalog_and_faq_installation(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    engine = app.state.runtime.engine
    with closing(engine.connect()) as db, db:
        db.execute("""INSERT INTO knowledge(question,answer,category,status,valid_until,source_key,updated_at)
            VALUES('옷이 언제 도착하나요?','기존 답변','배송','active','2099-01-01','moru-template:old','2026-01-01')""")
    with TestClient(app) as admin, TestClient(app) as public:
        assert '협곡 아이템 상점' in public.get('/shop').text
        catalog = public.get('/static/customer-data.json').json()
        assert catalog['patch'] == '26.23'
        assert all(len(role['items']) == 3 for role in catalog['roles'].values())
        assert len(catalog['boots']) == 16
        assert sum(catalog['items'][i]['price'] is not None for i in catalog['boots']) == 8
        assert len({record['id'] for record in catalog['faq']}) == 50
        assert len({record['question'] for record in catalog['faq']}) == 50
        assert all(record['source'] in catalog['sources'] and record['answer'] for record in catalog['faq'])
        path = '/api/knowledge/moru-candidates'
        assert admin.post(path, json={}).status_code == 401
        login = admin.post('/api/setup', json={'username': 'testadmin', 'password': 'temporary-test-password'})
        admin.headers['X-CSRF-Token'] = login.json()['csrf']
        assert admin.post('/api/settings', json={'reply_rules': {
            'tone': '정중한 말투', 'exception_policy': '담당자가 패치를 확인한 뒤 안내합니다.',
        }}).status_code == 200
        assert admin.post(path, json={}).json()['added'] == 50
        assert admin.post(path, json={}).json()['added'] == 0
        knowledge = admin.get('/api/knowledge').json()
        assert sum(row['status'] == 'active' for row in knowledge) == 50
        assert next(row for row in knowledge if row['source_key'] == 'moru-template:old')['status'] == 'inactive'
        assert not admin.get('/api/settings').json()['customer_auto_enabled']

        faq = next(record for record in catalog['faq'] if record['category'] == '장화')
        entry = {'title': '장화 문의', 'body': faq['question'], 'category': faq['category']}
        assert public.post('/api/customer/inquiries', json=entry,
                           headers={'X-Inquiry-Receipt': secrets.token_urlsafe(32)}).status_code == 201
        question, = admin.get('/api/questions', params={'channel': 'customer', 'status': 'review'}).json()
        draft = admin.post(f"/api/questions/{question['id']}/draft",
                           json={'expected_version': 1, 'expected_revision': 0, 'from_knowledge': True})
        assert draft.status_code == 200, draft.text
        assert draft.json()['draft'] == faq['answer']


def test_customer_workspace_uses_approved_evidence_and_exact_auto_replies(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    with TestClient(app) as public, TestClient(app) as admin:
        login = admin.post('/api/setup', json={'username': 'testadmin', 'password': 'temporary-test-password'})
        admin.headers['X-CSRF-Token'] = login.json()['csrf']
        assert admin.post('/api/settings', json={'reply_rules': {
            'tone': '정중한 말투', 'exception_policy': '담당자가 확인 후 안내합니다.',
        }}).status_code == 200
        question = '바지 안쪽 솔기는 어디서 재나요?'
        answer = '가랑이 봉제선부터 밑단까지 안쪽 솔기를 따라 재어 주세요.'
        policy = {'question': question, 'answer': answer, 'category': '사이즈',
                  'status': 'active', 'auto_allowed': True, 'source': 'MORU 치수 가이드'}
        source = admin.post('/api/knowledge', json=policy).json()
        assert source['status'] == 'active'

        def submit(title, body=question, category='사이즈'):
            headers = {'X-Inquiry-Receipt': secrets.token_urlsafe(32)}
            response = public.post('/api/customer/inquiries', json={
                'title': title, 'body': body, 'category': category,
            }, headers=headers)
            assert response.status_code == 201, response.text
            return headers

        receipt = submit('사이즈 문의')
        assert admin.get('/api/dashboard').json()['counts']['review'] == 1
        row, = admin.get('/api/questions', params={'channel': 'customer', 'status': 'review'}).json()
        assert admin.get('/api/questions', params={'channel': 'test'}).json() == []
        draft_path = f"/api/questions/{row['id']}/draft"
        generated = admin.post(draft_path, json={
            'expected_version': 1, 'expected_revision': 0, 'from_knowledge': True,
        })
        assert generated.status_code == 200, generated.text
        draft = generated.json()
        assert draft['draft'] == answer
        assert [record['id'] for record in draft['sources']] == [source['id']]
        assert public.get('/api/customer/inquiries', headers=receipt).json()['answer'] == ''
        assert admin.post(draft_path, json={
            'expected_version': 1, 'expected_revision': 0, 'draft': '이전 화면',
        }).status_code == 409

        assert admin.post('/api/settings', json={'customer_auto_enabled': True}).status_code == 200
        exact = submit(question)
        assert public.get('/api/customer/inquiries', headers=exact).json()['answer'] == answer
        unrelated_title = submit('다른 색상도 있나요?')
        assert not public.get('/api/customer/inquiries', headers=unrelated_title).json()['answered']
        variant = submit('사이즈 문의', question + ' 제 주문은요?')
        assert not public.get('/api/customer/inquiries', headers=variant).json()['answered']
        assert admin.post(draft_path, json={
            'expected_version': 1, 'expected_revision': draft['draft_revision'], 'draft': answer,
            'references': [{'id': source['id'], 'version': source['version'] + 1}],
        }).status_code == 400

        assert admin.post('/api/knowledge', json={**policy, 'answer': '다른 치수 기준을 사용해 주세요.'}).status_code == 200
        assert admin.get('/api/settings').json()['customer_auto_enabled'] is False
        assert admin.post('/api/settings', json={'customer_auto_enabled': True}).status_code == 200
        conflict = submit(question)
        assert not public.get('/api/customer/inquiries', headers=conflict).json()['answered']
        row, = admin.get('/api/questions', params={'channel': 'customer', 'status': 'posted'}).json()
        posted = admin.get(f"/api/questions/{row['id']}").json()
        assert posted['sources'][0]['answer'] == answer
        assert 'matches' not in posted

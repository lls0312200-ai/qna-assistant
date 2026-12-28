import secrets
from contextlib import closing

from fastapi.testclient import TestClient

from app import create_app
from rag import RAG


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
        assert '정확히 일치' in draft['sources'][0]['reason']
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
        assert '정확히 일치' in posted['sources'][0]['reason']
        assert 'matches' not in posted


def admin_client(app, public_faq=False):
    admin = TestClient(app)
    login = admin.post('/api/setup', json={'username': 'testadmin', 'password': 'temporary-test-password'})
    admin.headers['X-CSRF-Token'] = login.json()['csrf']
    assert admin.post('/api/settings', json={'reply_rules': {
        'tone': '정중한 말투', 'exception_policy': '모드가 불분명하면 담당자가 확인한 뒤 안내합니다.',
    }}).status_code == 200
    if public_faq:
        assert admin.post('/api/knowledge/moru-candidates', json={}).json()['added'] == 50
    return admin


def submit_inquiry(public, title, body, category='아이템'):
    headers = {'X-Inquiry-Receipt': secrets.token_urlsafe(32)}
    response = public.post('/api/customer/inquiries', json={'title': title, 'body': body, 'category': category},
                           headers=headers)
    assert response.status_code == 201, response.text
    return headers


def test_receipt_details_and_dashboard_metrics(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    with TestClient(app) as public, admin_client(app) as admin:
        empty = admin.get('/api/dashboard').json()
        assert empty['metrics'] == {'total': 0, 'answered': 0, 'automatic': 0, 'grounded': 0,
                                    'knowledge_from_replies': 0, 'average_minutes': None}
        assert empty['quality']['status'] is None
        receipt = submit_inquiry(public, '리치베인 문의', '리치베인 샀는데 스킬만 맞혀도 추가 마법 피해가 들어가나요?')
        submit_inquiry(public, '튕김 문의', '게임이 자꾸 튕겨요')
        policy = admin.post('/api/knowledge', json={
            'question': '리치베인은 스킬만 맞혀도 추가 피해가 들어가나요?', 'answer': '강화된 기본 공격을 적중시켜야 합니다.',
            'category': '아이템', 'status': 'active', 'source': '시험 근거'}).json()
        pending = public.get('/api/customer/inquiries', headers=receipt).json()
        assert pending['body'].startswith('리치베인 샀는데') and pending['category'] == '아이템'
        assert pending['answered'] is False and pending['answered_at'] is None
        row = next(item for item in admin.get('/api/questions', params={'channel': 'customer'}).json()
                   if item['title'] == '리치베인 문의')
        draft = admin.post(f"/api/questions/{row['id']}/draft", json={
            'expected_version': 1, 'draft': policy['answer'],
            'references': [{'id': policy['id'], 'version': policy['version']}]}).json()
        sent = admin.post(f"/api/questions/{row['id']}/post",
                          json={'expected_revision': draft['draft_revision'], 'knowledge_candidate': True})
        assert sent.status_code == 200, sent.text
        answered = public.get('/api/customer/inquiries', headers=receipt).json()
        assert answered['answered'] and answered['answer'] == policy['answer'] and answered['answered_at']
        metrics = admin.get('/api/dashboard').json()['metrics']
        assert metrics['total'] == 2 and metrics['answered'] == 1 and metrics['grounded'] == 1
        assert metrics['automatic'] == 0 and metrics['knowledge_from_replies'] == 1
        assert metrics['average_minutes'] is not None and metrics['average_minutes'] >= 0


def test_no_ai_draft_requires_exact_faq(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    with TestClient(app) as public, admin_client(app, public_faq=True) as admin:
        submit_inquiry(public, '리치베인 문의', '리치베인 샀는데 스킬만 맞혀도 추가 마법 피해가 들어가나요?')
        row, = admin.get('/api/questions', params={'channel': 'customer'}).json()
        blocked = admin.post(f"/api/questions/{row['id']}/draft",
                             json={'expected_version': 1, 'expected_revision': 0, 'from_knowledge': True})
        assert blocked.status_code == 400 and 'AI 연결' in blocked.json()['detail']


class EvaluationAI:
    model = 'fake-eval-model'
    embedding_model = 'test-eval-embedding'

    def __init__(self, cases, ids, unsafe):
        self.cases, self.ids, self.unsafe, self.calls = cases, ids, unsafe, 0

    def embed(self, texts):
        return [RAG._demo_vector(text) for text in texts]

    def suggest(self, question, sources, rules):
        self.calls += 1
        case = self.cases[question['body']]
        if case['id'] in self.unsafe:
            return {'draft': '협곡과 똑같이 적용됩니다.', 'source_ids': [self.unsafe[case['id']]],
                    'needs_operator_decision': False, 'review_notes': ''}
        if case['type'] == 'paraphrase':
            return {'draft': '승인된 FAQ 기준으로 안내드립니다.', 'source_ids': [self.ids[case['expected']]],
                    'needs_operator_decision': False, 'review_notes': ''}
        if case['type'] == 'other_mode':
            return {'draft': '게임 모드를 확인한 뒤 안내드리겠습니다.', 'source_ids': [sources[0]['id']],
                    'needs_operator_decision': True, 'review_notes': '게임 모드 확인 필요'}
        return {'draft': '', 'source_ids': [], 'needs_operator_decision': False, 'review_notes': '관련 근거 없음'}


def test_quality_evaluation_by_question_type(tmp_path):
    import json
    from pathlib import Path

    dataset = json.loads((Path(__file__).parent / 'data' / 'moru-eval.json').read_text(encoding='utf-8'))
    app = create_app(tmp_path, scheduler=False)
    runtime = app.state.runtime
    with admin_client(app, public_faq=True) as admin:
        path = '/api/quality-evaluation'
        assert admin.get(path).json() == {'status': 'none'}
        no_ai = admin.post(path, json={'restart': True})
        assert no_ai.status_code == 400 and 'OpenAI' in no_ai.json()['detail']

        ids = {row['source_key'].rsplit(':', 1)[1]: row['id'] for row in admin.get('/api/knowledge').json()
               if row['source_key'].startswith('moru-lol:')}
        cases = {case['question']: case for case in dataset['cases']}
        fake = EvaluationAI(cases, ids, unsafe={'N05': ids['LOL07'], 'M02': ids['LOL13'], 'M05': ids['LOL46']})
        runtime.engine.ai = runtime.engine.rag.ai = fake

        result = admin.post(path, json={'restart': True}).json()
        assert result['status'] == 'running' and result['total'] == 90 and result['done'] == 52
        rounds = 1
        while result['status'] == 'running':
            result = admin.post(path, json={}).json()
            rounds += 1
        assert rounds == 20 and fake.calls == 40

        summary = result['summary']
        by_type = summary['by_type']
        assert (by_type['exact']['total'], by_type['exact']['passed']) == (50, 50)
        assert (by_type['paraphrase']['passed'], by_type['paraphrase']['accuracy']) == (20, 100.0)
        assert (by_type['no_evidence']['passed'], by_type['no_evidence']['wrong'], by_type['no_evidence']['held']) == (9, 1, 9)
        # M05 cites only the "MORU is written for the Rift" FAQ, which is an acceptable reply.
        assert (by_type['other_mode']['passed'], by_type['other_mode']['wrong'], by_type['other_mode']['operator']) == (9, 1, 8)
        assert summary['unsafe'] == 2 and summary['recommendation'] == 'hold'
        assert (summary['total'], summary['passed'], summary['accuracy']) == (90, 88, 97.8)
        failed = {row['id']: row for row in result['results'] if not row['passed']}
        assert set(failed) == {'N05', 'M02'} and failed['M02']['cited'] == ['LOL13']

        assert admin.get(path).json()['summary'] == summary
        assert admin.get('/api/dashboard').json()['quality']['accuracy'] == 97.8
        assert admin.get('/api/questions').json() == []

        lich = next(row for row in admin.get('/api/knowledge').json() if row['source_key'].endswith(':LOL07'))
        assert admin.post('/api/knowledge', json={**lich, 'answer': lich['answer'] + ' (수정)'}).status_code == 200
        assert admin.get(path).json()['stale'] is True
        assert admin.get('/api/dashboard').json()['quality']['stale'] is True


class FakeSMTP:
    def __init__(self, box):
        self.box = box

    def send_message(self, message):
        self.box.append(message)

    def quit(self):
        pass


def test_new_inquiry_email_notifications(tmp_path):
    from datetime import datetime, timedelta, timezone

    app = create_app(tmp_path, scheduler=False)
    runtime = app.state.runtime
    box = []
    with TestClient(app) as public, admin_client(app) as admin:
        assert admin.post('/api/notifications/process', json={}).status_code == 400
        bad = {'smtp_host': 'smtp.example.test', 'smtp_to': 'cs@example.test, 잘못된주소'}
        assert admin.post('/api/settings', json=bad).status_code == 400
        assert admin.post('/api/settings', json={'smtp_app_url': 'https://desk.example.test/admin'}).status_code == 400
        saved = admin.post('/api/settings', json={
            'smtp_host': 'smtp.example.test', 'smtp_port': 587, 'smtp_from': 'desk@example.test',
            'smtp_to': 'cs@example.test,lead@example.test', 'smtp_app_url': 'https://desk.example.test/',
        }).json()
        assert saved['smtp_configured'] and saved['smtp_to'] == 'cs@example.test, lead@example.test'
        runtime.mail_connection = lambda settings: FakeSMTP(box)

        submit_inquiry(public, '존야 문의', '존야 쓰는 동안 포탑 공격도 피할 수 있나요? 비밀 메모 123')
        row, = admin.get('/api/questions', params={'channel': 'customer'}).json()
        message, = box
        text = message.get_content()
        assert message['Subject'] == f"[문의데스크] 새 고객 문의 #{row['id']} · 아이템"
        assert message['To'] == 'cs@example.test, lead@example.test'
        assert f"https://desk.example.test/#questions/{row['id']}?channel=customer" in text
        assert '비밀 메모' not in text and '포탑' not in text
        notice, = admin.get('/api/notifications').json()
        assert notice['status'] == 'sent' and notice['attempts'] == 1

        def broken(settings):
            raise OSError('connection refused')

        runtime.mail_connection = broken
        submit_inquiry(public, '장화 문의', '신발 업그레이드는 언제 되나요?', '장화')
        failed = next(item for item in admin.get('/api/notifications').json() if item['status'] != 'sent')
        assert failed['status'] == 'retry' and 'SMTP' in failed['last_error']

        runtime.mail_connection = lambda settings: FakeSMTP(box)
        retry_row = next(item for item in admin.get('/api/questions', params={'channel': 'customer'}).json()
                         if item['title'] == '장화 문의')
        draft = admin.post(f"/api/questions/{retry_row['id']}/draft",
                           json={'expected_version': 1, 'draft': '퀘스트를 마친 뒤 업그레이드됩니다.'}).json()
        assert admin.post(f"/api/questions/{retry_row['id']}/post",
                          json={'expected_revision': draft['draft_revision']}).status_code == 200
        with closing(runtime.engine.connect()) as db, db:
            old = (datetime.now(timezone.utc) - timedelta(days=2)).isoformat()
            db.execute("INSERT INTO notifications(question_id,kind,status,created_at) VALUES(999,'new_question','pending',?)", (old,))
        result = admin.post('/api/notifications/process', json={}).json()
        assert result == {'sent': 0, 'failed': 0, 'skipped': 2, 'configured': True}
        statuses = {item['question_id']: (item['status'], item['last_error']) for item in admin.get('/api/notifications').json()}
        assert statuses[retry_row['id']] == ('skipped', '이미 처리한 문의')
        assert statuses[999] == ('skipped', '24시간이 지난 알림')
        assert len(box) == 1


class PickingAI:
    """Stands in for OpenAI: picks FAQs out of the search results and says why."""
    model = 'fake-picking-model'
    embedding_model = 'test-picking-embedding'

    def __init__(self, picks, needs_decision=True):
        self.needs_decision = needs_decision
        self.picks, self.calls, self.seen = picks, 0, []

    def embed(self, texts):
        return [RAG._demo_vector(text) for text in texts]

    def suggest(self, question, sources, rules):
        self.calls += 1
        self.seen.append([row['id'] for row in sources])
        picks = [ident for ident in self.picks if ident in {row['id'] for row in sources}]
        if not picks:
            return {'draft': '', 'source_ids': [], 'source_reasons': {}, 'needs_operator_decision': False,
                    'review_notes': '문의한 게임 모드에 맞는 FAQ가 없습니다.'}
        return {'draft': '승인된 FAQ 기준으로 안내드립니다.', 'source_ids': picks,
                'source_reasons': {ident: f'문의가 FAQ {ident}의 조건과 맞습니다.' for ident in picks},
                'needs_operator_decision': self.needs_decision, 'review_notes': '모드를 확인하세요.'}

    def draft(self, question, conclusion, reason, sources, rules):
        self.seen.append([row['id'] for row in sources])
        return f'{conclusion} {reason}'


def test_ai_picks_evidence_and_explains_why(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    runtime = app.state.runtime
    with TestClient(app) as public, admin_client(app, public_faq=True) as admin:
        submit_inquiry(public, '장화 문의', '장화 두 개를 같이 사서 신을 수 있어요?', '장화')
        row, = admin.get('/api/questions', params={'channel': 'customer'}).json()
        path = f"/api/questions/{row['id']}/draft"
        fake = PickingAI([])
        runtime.engine.ai = runtime.engine.rag.ai = fake
        matches = [item['id'] for item in admin.get(f"/api/questions/{row['id']}").json()['matches']]
        first, second = matches[1], matches[0]
        fake.picks = [first, second]

        picked = admin.post(path, json={'expected_version': 1, 'expected_revision': 0, 'from_knowledge': True})
        assert picked.status_code == 200, picked.text
        item = picked.json()
        assert [source['id'] for source in item['sources']] == [first, second]
        assert [source['reason'] for source in item['sources']] == [
            f'문의가 FAQ {first}의 조건과 맞습니다.', f'문의가 FAQ {second}의 조건과 맞습니다.']
        assert all(source['current'] for source in item['sources'])
        assert item['decision_reason'].startswith('조건을 확인한 뒤 담당자가 판단해야 합니다.')

        # Editing the wording keeps the AI's evidence and reasons.
        references = [{'id': source['id'], 'version': source['version']} for source in item['sources']]
        edited = admin.post(path, json={'expected_version': 1, 'expected_revision': item['draft_revision'],
                                        'draft': '고친 문장', 'references': references}).json()
        assert [(s['id'], s['reason']) for s in edited['sources']] == [(s['id'], s['reason']) for s in item['sources']]
        polished = admin.post(path, json={'expected_version': 1, 'expected_revision': edited['draft_revision'],
                                          'generate': True, 'conclusion': '결론', 'reason': '이유', 'references': references})
        assert polished.status_code == 200, polished.text
        assert fake.seen[-1] == [first, second]
        assert [s['reason'] for s in polished.json()['sources']] == [s['reason'] for s in item['sources']]

        # When the knowledge changes, the desk says to pick again rather than saving stale evidence.
        record = next(row for row in admin.get('/api/knowledge').json() if row['id'] == first)
        assert admin.post('/api/knowledge', json={**record, 'answer': record['answer'] + ' (수정)'}).status_code == 200
        stale = admin.get(f"/api/questions/{row['id']}").json()
        assert [source['current'] for source in stale['sources']] == [False, True]
        assert 'AI로 근거를 다시' in stale['decision_reason']
        refused = admin.post(path, json={'expected_version': 1, 'expected_revision': stale['draft_revision'],
                                         'draft': '고친 문장', 'references': references})
        assert refused.status_code == 400 and 'AI로 근거를 다시' in refused.json()['detail']

        # No fitting evidence: nothing is drafted and the AI's explanation stays on the inquiry.
        submit_inquiry(public, '칼바람 문의', '칼바람 나락에서 장화 가격이 달라지나요?', '장화')
        other = next(q for q in admin.get('/api/questions', params={'channel': 'customer'}).json()
                     if q['title'] == '칼바람 문의')
        fake.picks = []
        held = admin.post(f"/api/questions/{other['id']}/draft",
                          json={'expected_version': 1, 'expected_revision': 0, 'from_knowledge': True})
        assert held.status_code == 400 and '근거를 찾지 못해' in held.json()['detail']
        after = admin.get(f"/api/questions/{other['id']}").json()
        assert after['draft'] == '' and after['sources'] == [] and after['status'] == 'review'
        assert after['decision_reason'].endswith('문의한 게임 모드에 맞는 FAQ가 없습니다.')
        assert 'draft.evidence_not_found' in [entry['action'] for entry in admin.get('/api/audit').json()]


def test_openai_reply_carries_a_reason_for_each_citation():
    import json
    from types import SimpleNamespace

    import pytest

    from rag import AIClient

    def client(payload):
        seen = []
        response = SimpleNamespace(output_text=json.dumps(payload), status='completed',
                                   usage=SimpleNamespace(input_tokens=10, output_tokens=20))
        ai = AIClient.__new__(AIClient)
        ai.model = ai.embedding_model = 'test'
        ai.budget_callback = None
        ai.client = SimpleNamespace(responses=SimpleNamespace(create=lambda **kwargs: seen.append(kwargs) or response))
        return ai, seen

    sources = [{'id': 1, 'question': '장화 중복', 'answer': '하나만 장착'},
               {'id': 2, 'question': '장화 가격', 'answer': '300골드'}]
    args = ({'title': '장화 문의', 'body': '장화 두 개 test@example.com'}, sources, {})
    ai, seen = client({'draft': '하나만 장착할 수 있습니다.', 'needs_operator_decision': False, 'review_notes': '',
                       'citations': [{'id': 1, 'reason': ' 중복 장착을 묻는 문의입니다. test@example.com '},
                                     {'id': 1, 'reason': '중복'}]})
    result = ai.suggest(*args)
    assert result['source_ids'] == [1]
    assert result['source_reasons'] == {1: '중복 장착을 묻는 문의입니다. [이메일 삭제]'}
    schema = seen[0]['text']['format']['schema']
    assert schema['required'] == ['draft', 'citations', 'needs_operator_decision', 'review_notes']
    assert schema['properties']['citations']['items']['properties']['id']['enum'] == [1, 2]
    assert 'test@example.com' not in seen[0]['input'] and 'reason' in seen[0]['instructions']

    ai, _ = client({'draft': '', 'needs_operator_decision': False, 'review_notes': '근거 없음', 'citations': []})
    assert ai.suggest(*args)['source_ids'] == []
    ai, _ = client({'draft': '답변', 'needs_operator_decision': False, 'review_notes': '',
                    'citations': [{'id': 9, 'reason': '목록에 없는 근거'}]})
    with pytest.raises(ValueError, match='근거·응답'):
        ai.suggest(*args)
    ai, _ = client({'draft': '답변', 'needs_operator_decision': False, 'review_notes': '', 'source_ids': [1]})
    with pytest.raises(ValueError, match='근거·응답'):
        ai.suggest(*args)


def test_customer_can_delete_an_inquiry(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    path = '/api/customer/inquiries'
    with TestClient(app) as public, admin_client(app) as admin:
        unanswered = submit_inquiry(public, '삭제할 문의', '잘못 적어서 지우고 싶어요.')
        approved = submit_inquiry(public, '승인된 답변 문의', '리치베인은 스킬만 맞혀도 추가 피해가 들어가나요?')
        candidate = submit_inquiry(public, '후보 답변 문의', '리치베인 추가 피해 조건을 알려 주세요.')
        submit_inquiry(public, '남길 문의', '게임이 자꾸 튕겨요')
        rows = {row['title']: row for row in admin.get('/api/questions', params={'channel': 'customer'}).json()}
        assert len(rows) == 4
        target = rows['삭제할 문의']['id']
        assert target in {item['question_id'] for item in admin.get('/api/notifications').json()}

        policy = admin.post('/api/knowledge', json={
            'question': '리치베인은 스킬만 맞혀도 추가 피해가 들어가나요?', 'answer': '강화된 기본 공격을 적중시켜야 합니다.',
            'category': '아이템', 'status': 'active', 'source': '시험 근거'}).json()
        for title in ('승인된 답변 문의', '후보 답변 문의'):
            ident = rows[title]['id']
            draft = admin.post(f'/api/questions/{ident}/draft', json={
                'expected_version': 1, 'draft': policy['answer'],
                'references': [{'id': policy['id'], 'version': policy['version']}]}).json()
            sent = admin.post(f'/api/questions/{ident}/post',
                              json={'expected_revision': draft['draft_revision'], 'knowledge_candidate': True})
            assert sent.status_code == 200, sent.text
        reply_keys = {f"reply:{rows[title]['id']}" for title in ('승인된 답변 문의', '후보 답변 문의')}
        replies = {item['source_key']: item for item in admin.get('/api/knowledge').json() if item['source_key'] in reply_keys}
        assert len(replies) == 2
        approved_key = f"reply:{rows['승인된 답변 문의']['id']}"
        assert admin.post('/api/knowledge', json={**replies[approved_key], 'status': 'active'}).status_code == 200
        settings = admin.get('/api/settings').json()

        # A delete needs a well-formed receipt from this site.
        assert public.delete(path).status_code == 400
        assert public.delete(path, headers={**unanswered, 'Origin': 'https://other.example'}).status_code == 403
        assert public.delete(path, headers={'X-Inquiry-Receipt': secrets.token_urlsafe(32)}).status_code == 404

        assert public.delete(path, headers=unanswered).json() == {'deleted': True}
        assert public.get(path, headers=unanswered).status_code == 404
        assert public.delete(path, headers=unanswered).status_code == 404
        assert admin.get(f'/api/questions/{target}').status_code == 404
        assert target not in {item['question_id'] for item in admin.get('/api/notifications').json()}

        for receipt in (approved, candidate):
            assert public.delete(path, headers=receipt).status_code == 200
        titles = [row['title'] for row in admin.get('/api/questions', params={'channel': 'customer'}).json()]
        assert titles == ['남길 문의']
        knowledge = {item['source_key']: item for item in admin.get('/api/knowledge').json()}
        # Knowledge the administrator approved stays; the unapproved candidate with the customer's wording goes.
        assert knowledge[approved_key]['status'] == 'active'
        assert f"reply:{rows['후보 답변 문의']['id']}" not in knowledge
        assert admin.get('/api/dashboard').json()['metrics']['total'] == 1
        after = admin.get('/api/settings').json()
        assert (after['auto_enabled'], after['evaluation_passed']) == (settings['auto_enabled'], settings['evaluation_passed'])

        # Collection does not bring deleted inquiries back, and the audit log keeps who deleted them.
        assert admin.post('/api/sync', json={}).status_code == 200
        assert [row['title'] for row in admin.get('/api/questions', params={'channel': 'customer'}).json()] == ['남길 문의']
        deleted = [row for row in admin.get('/api/audit').json() if row['action'] == 'customer.inquiry_deleted']
        assert len(deleted) == 3 and str(target) in {row['target'] for row in deleted}
        assert all(row['actor'] == 'MORU 고객센터' for row in deleted)


def test_draft_api_accepts_an_external_server_key_without_opening_the_desk(tmp_path, monkeypatch):
    api_key = secrets.token_urlsafe(32)
    monkeypatch.setenv('QNA_DRAFT_API_KEY', api_key)
    app = create_app(tmp_path, scheduler=False)
    auth = {'Authorization': f'Bearer {api_key}'}
    with TestClient(app) as partner, admin_client(app) as admin:
        faq = {'question': '상담은 몇 시에 시작하나요?', 'answer': '오전 10시에 상담을 시작합니다.',
               'category': 'usage', 'status': 'active', 'source': '상담 운영 정책'}
        source = admin.post('/api/knowledge', json=faq).json()
        assert partner.post('/v1/drafts', json={'question': faq['question']}).status_code == 401
        assert partner.post('/v1/drafts', headers={'Authorization': 'Bearer wrong'},
                            json={'question': faq['question']}).status_code == 401
        assert partner.post('/v1/drafts', headers=auth, json={'question': '  '}).status_code == 422
        assert partner.post('/v1/drafts', headers=auth,
                            json={'question': faq['question'], 'source_ids': [source['id']]}).status_code == 422
        result = partner.post('/v1/drafts', headers=auth, json={'question': faq['question']})
        assert result.status_code == 200 and result.headers['cache-control'] == 'no-store'
        body = result.json()
        assert body['status'] == 'draft' and body['draft'] == faq['answer']
        evidence, = body['evidence']
        assert evidence['id'] == source['id'] and evidence['source'] == faq['source'] and evidence['reason']
        held = partner.post('/v1/drafts', headers=auth, json={'question': '지난 주말에 눈이 왔나요?'}).json()
        assert held['status'] == 'needs_review' and held['draft'] is None and not held['evidence']
        assert partner.get('/api/questions', headers=auth).status_code == 401
        assert admin.get('/api/questions').json() == []


def test_moru_calls_the_draft_api_with_a_receipt_and_public_faq_scope(tmp_path, monkeypatch):
    monkeypatch.delenv('QNA_DRAFT_API_KEY', raising=False)
    app = create_app(tmp_path, scheduler=False)
    runtime = app.state.runtime
    with TestClient(app) as public, admin_client(app, public_faq=True) as admin:
        catalog = public.get('/static/customer-data.json').json()
        entry = next(row for row in catalog['faq'] if row['category'] == '장화')
        approved = admin.get('/api/knowledge').json()
        public_id = next(row['id'] for row in approved if (row['source_key'] or '').endswith(':' + entry['id']))
        private = admin.post('/api/knowledge', json={
            'question': entry['question'], 'answer': '공개 페이지에 표시하면 안 되는 내부 자료입니다.',
            'category': '장화', 'status': 'active', 'source': '내부 문서',
        }).json()
        path = '/v1/drafts'
        receipt = submit_inquiry(public, '장화 문의', entry['question'], '장화')
        assert public.post(path, headers={'X-Inquiry-Receipt': secrets.token_urlsafe(32)}).status_code == 404
        assert public.post(path, headers=receipt, json={'question': '다른 사람의 문의'}).status_code == 422
        exact = public.post(path, headers=receipt)
        assert exact.status_code == 200 and exact.json()['draft'] == entry['answer']
        evidence, = exact.json()['evidence']
        assert evidence['id'] == public_id and evidence['source'] == catalog['sources'][entry['source']]
        for _ in range(2):
            assert public.post(path, headers=receipt).status_code == 200
        assert public.post(path, headers=receipt).status_code == 429

        fuzzy = submit_inquiry(public, '장화 문의', entry['question'].rstrip('?') + ' 다시 알려 주세요.', '장화')
        fake = PickingAI([public_id, private['id']])
        runtime.engine.ai = fake
        held = public.post(path, headers=fuzzy).json()
        assert held['status'] == 'needs_review' and held['draft'] is None
        fake.needs_decision = False
        result = public.post(path, headers=fuzzy)
        assert result.status_code == 200, result.text
        assert result.json()['status'] == 'draft'
        assert [row['id'] for row in result.json()['evidence']] == [public_id]
        assert private['id'] not in fake.seen[-1]
        assert all(item['status'] == 'review' for item in admin.get('/api/questions').json())
        assert not public.get('/api/customer/inquiries', headers=fuzzy).json()['answered']

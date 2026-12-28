"""API workspace regression tests. No network or production credentials needed."""

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event

from fastapi.testclient import TestClient

from app import create_app
from check_customer_portal import admin_client
from rag import RAG

BASE = '/api/workspace'
QUESTION = '언제 문을 여나요?'


def join(app, name):
    client = TestClient(app)
    result = client.post(BASE + '/register', json={'name': name, 'username': name, 'password': 'sample-pass123'})
    assert result.status_code == 200, result.text
    data = client.get(BASE).json()
    client.headers['X-CSRF-Token'] = data['csrf']
    assert data['faqs'] == [] and data['keys'] == []
    return client


def issue(client):
    key = client.post(BASE + '/keys', json={'label': '웹사이트'})
    assert key.status_code == 201, key.text
    return key.json()


def faq(client, answer, question=QUESTION):
    result = client.post(BASE + '/faqs', json={'question': question, 'answer': answer})
    assert result.status_code == 201, result.text
    return result.json()['id']


def call(client, key, question=QUESTION, **extra):
    return client.post(
        '/v1/drafts', headers={'Authorization': 'Bearer ' + key['key']}, json={'question': question, **extra}
    )


def limits(admin, wid, **updates):
    values = {'enabled': True, 'hourly_limit': 60, 'monthly_limit': 100, 'budget_krw': 100, **updates}
    result = admin.put('/api/admin/workspaces/' + str(wid), json=values)
    assert result.status_code == 200, result.text


def test_scope_and_lifecycle(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    with admin_client(app, public_faq=True) as admin, join(app, 'apple') as a, join(app, 'banana') as b:
        assert a.get('/api/questions').status_code == 401
        assert b.get('/api/admin/workspaces').status_code == 401
        assert admin.get(BASE).status_code == 401
        assert a.get('/admin/workspaces').status_code == 401
        assert admin.get('/admin/workspaces').status_code == 200
        assert a.post(BASE + '/keys', headers={'X-CSRF-Token': 'invalid'}, json={'label': 'x'}).status_code == 403
        assert (
            a.post(
                BASE + '/register', json={'username': 'APPLE', 'name': 'other', 'password': 'sample-pass123'}
            ).status_code
            == 409
        )
        assert (
            a.post(
                BASE + '/register',
                json={'username': 'new', 'name': 'other', 'password': 'sample-pass123', 'role': 'admin'},
            ).status_code
            == 422
        )
        ka, kb = issue(a), issue(b)
        assert ka['key'] not in a.get(BASE).text
        assert 'token_hash' not in a.get(BASE).text
        fa = faq(a, '오전 10시입니다.')
        faq(b, '오후 2시입니다.')
        assert (
            a.put(BASE + '/rules', json={'tone': '간결하게', 'exception_policy': '담당자에게 전달'}).status_code
            == 200
        )
        assert b.get(BASE).json()['rules']['tone'] != '간결하게'
        assert b.delete(BASE + f'/faqs/{fa}').status_code == 404
        assert b.put(BASE + f'/faqs/{fa}', json={'question': '새 문의', 'answer': '새 답변'}).status_code == 404
        assert b.delete(BASE + f'/keys/{ka["id"]}').status_code == 404
        assert b.post(BASE + f'/keys/{ka["id"]}/rotate').status_code == 404
        assert call(b, ka, workspace_id=b.get(BASE).json()['id']).status_code == 422
        assert call(b, ka).json()['draft'] == '오전 10시입니다.'
        assert call(a, kb).json()['draft'] == '오후 2시입니다.'
        moru = admin.get('/static/customer-data.json').json()['faq'][0]
        assert call(a, ka, moru['question']).json()['status'] == 'needs_review'
        assert a.get(BASE).json()['usage']['calls'] == 2 and b.get(BASE).json()['usage']['calls'] == 1
        assert a.get(BASE).json()['usage']['estimated_krw'] == 0
        assert (
            a.put(BASE + f'/faqs/{fa}', json={'question': QUESTION, 'answer': '오전 9시입니다.'}).status_code
            == 200
        )
        rotated = a.post(BASE + f'/keys/{ka["id"]}/rotate').json()
        assert call(a, ka).status_code == 401
        assert call(a, rotated).json()['draft'] == '오전 9시입니다.'
        assert a.delete(BASE + f'/faqs/{fa}').status_code == 200
        assert call(a, rotated).json()['status'] == 'needs_review'
        assert a.delete(BASE + f'/keys/{rotated["id"]}').status_code == 200
        assert call(a, rotated).status_code == 401
        assert a.post(BASE + '/logout').status_code == 200
        assert a.get(BASE).status_code == 401
        assert a.post(BASE + '/login', json={'username': 'apple', 'password': 'sample-pass123'}).status_code == 200
        assert a.get(BASE).json()['usage']['calls'] == 4
        assert len(admin.get('/api/admin/workspaces').json()) == 2
        limits(admin, b.get(BASE).json()['id'], enabled=False)
        assert b.get(BASE).status_code == 401 and call(b, kb).status_code == 401
        assert (
            b.post(BASE + '/login', json={'username': 'banana', 'password': 'sample-pass123'}).status_code == 401
        )


def test_concurrent_quota_is_shared_by_keys_and_survives_restart(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    with admin_client(app) as admin, join(app, 'alpha') as a, join(app, 'bravo') as b:
        wid = a.get(BASE).json()['id']
        limits(admin, wid, monthly_limit=3)
        keys = [issue(a), issue(a)]
        faq(a, '10시')
        other = create_app(tmp_path, scheduler=False)
        with TestClient(other) as second, ThreadPoolExecutor(6) as pool:
            results = list(pool.map(lambda n: call(a if n % 2 else second, keys[n % 2]), range(10)))
        assert sum(r.status_code == 200 for r in results) == 3
        assert sum(r.status_code == 429 and 'Retry-After' in r.headers for r in results) == 7
        limits(admin, wid, monthly_limit=5, hourly_limit=3)
        assert call(a, issue(a)).status_code == 429
        assert a.get(BASE).json()['usage']['drafts'] == 3
        assert call(b, issue(b)).status_code == 200


class MeteredAI:
    embedding_model = 'test-embed'

    def __init__(self, meter, sync=None, fail=False):
        self.meter, self.sync, self.fail = meter, sync, fail

    def close(self):
        pass

    def embed(self, texts):
        return [RAG._demo_vector(t) for t in texts]

    def suggest(self, question, sources, rules):
        usage = {'reservation_id': uuid.uuid4().hex, 'input_tokens': 1000, 'output_tokens': 100}
        self.meter('reserve', 'draft', usage)
        if self.sync:
            self.sync()
        if self.fail:
            self.meter('fail', 'draft', usage)
            raise ValueError('provider unavailable')
        self.meter('settle', 'draft', {**usage, 'input_tokens': 100, 'output_tokens': 10})
        return {
            'draft': sources[0]['answer'],
            'source_ids': [sources[0]['id']],
            'review_notes': '',
            'needs_operator_decision': False,
        }


def test_independent_ai_and_usage(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    barrier = Barrier(3, timeout=8)
    runtime = app.state.runtime
    runtime.provider = lambda settings, meter: MeteredAI(meter, barrier.wait)
    with admin_client(app) as admin, join(app, 'alpha') as a, join(app, 'bravo') as b:
        ka, kb = issue(a), issue(b)
        for c, t in [(a, '오전 10시'), (b, '오후 3시')]:
            faq(c, t)
            limits(admin, c.get(BASE).json()['id'])
        with ThreadPoolExecutor(3) as pool:
            jobs = [pool.submit(call, c, k, '언제 영업해요?') for c, k in [(a, ka), (b, kb), (a, ka)]]
            assert [job.result().json()['draft'] for job in jobs] == ['오전 10시', '오후 3시', '오전 10시']
        u1, u2 = [c.get(BASE).json()['usage'] for c in (a, b)]
        assert (u1['estimated_krw'], u2['estimated_krw']) == (0.6, 0.3)
        assert u1['tokens'] == 220 and u1['pending_krw'] == 0
        assert runtime.usage_summary()['estimated_krw'] == 0
        limits(admin, a.get(BASE).json()['id'], budget_krw=1)
        assert call(a, ka, '영업시간은?').status_code == 429
        assert call(a, ka).status_code == 200
        runtime.provider = lambda settings, meter: MeteredAI(meter, fail=True)
        assert call(b, kb, '영업시간은?').status_code == 503
        assert b.get(BASE).json()['usage']['pending_krw'] == 3


def test_concurrent_budget_and_inflight_rotation(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    entered, release = Event(), Event()

    def wait():
        entered.set()
        assert release.wait(8)

    runtime = app.state.runtime
    runtime.provider = lambda settings, meter: MeteredAI(meter, wait)
    with admin_client(app) as admin, join(app, 'alpha') as a, ThreadPoolExecutor(2) as pool:
        k = issue(a)
        faq(a, '오전 10시')
        limits(admin, a.get(BASE).json()['id'], budget_krw=4)
        job = pool.submit(call, a, k, '몇 시부터 시작할까요?')
        assert entered.wait(8)
        try:
            assert call(a, k, '몇 시부터 시작할까요?').status_code == 429
            assert a.post(BASE + f'/keys/{k["id"]}/rotate').status_code == 200
        finally:
            release.set()
        assert job.result().status_code == 401
        assert a.get(BASE).json()['usage']['estimated_krw'] == 0.3


def test_scoped_categories_and_stale_faq(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    runtime = app.state.runtime
    with admin_client(app) as admin, join(app, 'alpha') as a:
        k = issue(a)
        limits(admin, a.get(BASE).json()['id'])
        for category, answer in [('서울', '오전 10시'), ('부산', '오후 2시')]:
            result = a.post(BASE + '/faqs', json={'question': QUESTION, 'answer': answer, 'category': category})
            assert result.status_code == 201
        last_id = result.json()['id']

        def unexpected(*args):
            raise AssertionError('Exact FAQ answers must not initialize the AI client')

        runtime.provider = unexpected
        for category, answer in [('서울', '오전 10시'), ('부산', '오후 2시')]:
            assert call(a, k, category=category).json()['draft'] == answer
        assert call(a, k, category='대구').json()['status'] == 'needs_review'

        def edit():
            with TestClient(app) as editor:
                editor.cookies.update(a.cookies)
                editor.headers['X-CSRF-Token'] = a.headers['X-CSRF-Token']
                assert editor.delete(BASE + f'/faqs/{last_id}').status_code == 200

        runtime.provider = lambda settings, meter: MeteredAI(meter, edit)
        stale = call(a, k, '몇 시부터 문을 열어요?', category='부산')
        assert stale.status_code == 409 and '오후 2시' not in stale.text
        assert call(a, k, category='부산').json()['status'] == 'needs_review'
        usage = a.get(BASE).json()['usage']
        assert (usage['drafts'], usage['reviews'], usage['failures']) == (2, 2, 1)
        assert usage['estimated_krw'] == 0.3

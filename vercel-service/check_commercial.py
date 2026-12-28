"""Provider calls are replaced locally. No payment or production credentials are used."""

import time
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
from fastapi.testclient import TestClient

import billing
from app import create_app
from check_workspaces import (
    BASE,
    QUESTION,
    admin_client,
    call,
    faq,
    issue,
    join,
    limits,
)

ORDERS = BASE + '/orders'
EVAL = BASE + '/evaluations'


def configure(monkeypatch, mode='live'):
    monkeypatch.setenv('QNA_TOSS_MODE', mode)
    for name, kind in [('TOSS_CLIENT_KEY', 'ck'), ('TOSS_SECRET_KEY', 'sk')]:
        monkeypatch.setenv(name, f'{mode}_{kind}_' + 'fixture')


def order(customer, plan='starter'):
    response = customer.post(ORDERS, json={'plan': plan})
    assert response.status_code == 201, response.text
    assert 'secret' not in response.text.lower()
    data = response.json()
    return {'orderId': data['orderId'], 'paymentKey': 'payment-for-' + data['orderId'], 'amount': data['amount']}


def verified(body, **changed):
    return {
        'status': 'DONE',
        'orderId': body['orderId'],
        'paymentKey': body['paymentKey'],
        'currency': 'KRW',
        'totalAmount': body['amount'],
        'balanceAmount': body['amount'],
        **changed,
    }


def test_catalog_contract_and_safe_defaults(tmp_path, monkeypatch):
    app = create_app(tmp_path, scheduler=False)
    monkeypatch.delenv('QNA_TOSS_MODE', raising=False)
    with join(app, 'alpha') as a, TestClient(app) as public:
        for path in ('/developers/plans', '/developers/docs', '/static/plans.js', '/static/api-docs.js'):
            assert public.get(path).status_code == 200
        assert 'tosspayments.com' not in public.get('/developers').headers['Content-Security-Policy']
        spec = public.get('/v1/openapi.json').json()
        assert list(spec['paths']) == ['/v1/drafts']
        request = spec['paths']['/v1/drafts']['post']
        assert request['security'] == [{'serverKey': []}]
        assert request['requestBody']['content']['application/json']['schema']['required'] == ['question']
        assert public.get(BASE + '/plans').json()['mode'] == 'off'
        assert public.get(ORDERS).status_code == 401
        assert a.post(ORDERS, json={'plan': 'starter'}).status_code == 503
        configure(monkeypatch)
        monkeypatch.setenv('TOSS_SECRET_KEY', 'test_sk_fixture')
        assert a.post(ORDERS, json={'plan': 'pro'}).status_code == 503
        assert a.post(ORDERS, json={'plan': 'starter', 'amount': 100}).status_code == 422
        assert a.post(ORDERS, json={'plan': 'starter'}, headers={'X-CSRF-Token': ''}).status_code == 403


def test_pass_is_scoped_and_applied_once(tmp_path, monkeypatch):
    configure(monkeypatch)
    app = create_app(tmp_path, scheduler=False)
    with admin_client(app) as admin, join(app, 'alpha') as a, join(app, 'bravo') as b:
        key = issue(a)
        faq(a, '오전 10시입니다.')
        assert call(a, key).status_code == 200
        body = order(a)
        assert order(a) == body
        assert b.post(ORDERS + '/confirm', json=body).status_code == 404
        assert a.post(ORDERS + '/confirm', json={**body, 'amount': 100}).status_code == 409
        seen = []

        def pay(url, **kwargs):
            assert url == billing.TOSS + '/confirm'
            assert kwargs['auth'][1] == '' and kwargs['json'] == body
            seen.append(kwargs['headers']['Idempotency-Key'])
            return httpx.Response(200, json=verified(body))

        monkeypatch.setattr(billing.httpx, 'post', pay)
        for _ in range(2):
            assert a.post(ORDERS + '/confirm', json=body).json() == {'status': 'paid'}
        assert seen == [body['orderId']]
        assert a.post(ORDERS, json={'plan': 'pro'}).status_code == 409
        current = a.get(BASE).json()
        assert (
            current['plan'] == 'starter'
            and current['monthly_limit'] == 1000
            and current['valid_until'] > time.time()
        )
        assert current['usage']['calls'] == 0
        assert b.get(BASE).json()['plan'] == 'free' and b.get(ORDERS).json() == []
        assert body['paymentKey'] not in a.get(ORDERS).text
        assert call(a, key).status_code == 200 and call(a, key).status_code == 200
        assert a.get(BASE).json()['usage']['calls'] == 2
        assert any(
            x['plan'] == 'starter' and x['usage']['calls'] == 2 for x in admin.get('/api/admin/workspaces').json()
        )
        limits(admin, current['id'], monthly_limit=1, budget_krw=0)
        assert a.get(BASE).json()['monthly_limit'] == 1000
        with app.state.runtime.workspaces.transaction(True) as db:
            db.execute('UPDATE api_orders SET valid_until=1 WHERE order_id=?', (body['orderId'],))
        assert a.get(BASE).json()['usage']['calls'] == 1
        assert call(a, key).status_code == 429


def test_sandbox_never_entitles_or_charges_twice(tmp_path, monkeypatch):
    configure(monkeypatch, 'test')
    app = create_app(tmp_path, scheduler=False)
    pending, finish = Event(), Event()
    with join(app, 'alpha') as a, ThreadPoolExecutor(2) as pool:
        body = order(a, 'pro')

        def wait(url, **kw):
            pending.set()
            assert finish.wait(8)
            return httpx.Response(200, json=verified(body))

        monkeypatch.setattr(billing.httpx, 'post', wait)
        job = pool.submit(a.post, ORDERS + '/confirm', json=body)
        assert pending.wait(8)
        try:
            assert a.post(ORDERS + '/confirm', json=body).status_code == 409
            assert a.post(ORDERS, json={'plan': 'starter'}).status_code == 409
        finally:
            finish.set()
        assert job.result().json()['status'] == 'tested'
        assert a.get(BASE).json()['plan'] == 'free'


def test_payment_recovery_and_verified_cancellation(tmp_path, monkeypatch):
    configure(monkeypatch)
    with join(create_app(tmp_path, scheduler=False), 'alpha') as a:
        body = order(a)

        def timeout(*args, **kw):
            raise httpx.TimeoutException('delayed')

        monkeypatch.setattr(billing.httpx, 'post', timeout)
        assert a.post(ORDERS + '/confirm', json=body).status_code == 502
        assert a.get(BASE).json()['plan'] == 'free'
        refresh = ORDERS + '/' + body['orderId'] + '/refresh'
        for bad in ({'totalAmount': 1}, {'paymentKey': 'wrong'}, {'orderId': 'other'}, {'currency': 'USD'}):
            monkeypatch.setattr(
                billing.httpx, 'get', lambda *args, bad=bad, **kw: httpx.Response(200, json=verified(body, **bad))
            )
            assert a.post(refresh).status_code == 502
            assert a.get(BASE).json()['plan'] == 'free'
        monkeypatch.setattr(billing.httpx, 'get', lambda *args, **kw: httpx.Response(200, json=verified(body)))
        assert a.post(refresh).json()['status'] == 'paid'
        expiry = a.get(BASE).json()['valid_until']
        event = {'eventType': 'PAYMENT_STATUS_CHANGED', 'data': {'orderId': body['orderId'], 'status': 'CANCELED'}}
        path = BASE + '/toss/webhook'
        assert a.post(path, json=event).status_code == 200
        assert a.get(BASE).json()['valid_until'] == expiry
        monkeypatch.setattr(
            billing.httpx,
            'get',
            lambda *args, **kw: httpx.Response(200, json=verified(body, status='CANCELED', balanceAmount=0)),
        )
        assert a.post(path, json=event).status_code == 200
        assert a.get(BASE).json()['plan'] == 'free'


def test_tenant_evaluations(tmp_path):
    app = create_app(tmp_path, scheduler=False)
    with join(app, 'alpha') as a, join(app, 'bravo') as b:
        ident = faq(a, '오전 10시입니다.')
        example = {'question': QUESTION, 'expected_id': ident, 'phrase': '10시'}
        assert b.post(EVAL, json=example).status_code == 404
        assert a.post(EVAL, json={'question': '테스트', 'phrase': '정답'}).status_code == 422
        case = a.post(EVAL, json=example).json()['id']
        url = EVAL + '/' + str(case)
        assert b.get(EVAL).json()['cases'] == []
        assert b.post(url + '/run').status_code == 404 and b.delete(url).status_code == 404
        assert a.post(url + '/run').status_code == 409
        issue(a)
        assert a.post(url + '/run').json()['passed']
        assert a.post(EVAL, json=example).status_code == 409
        for question, target, passed in [
            ('주소가 어디인가요?', None, True),
            ('몇 시에 영업하나요?', ident, False),
        ]:
            other = a.post(EVAL, json={'question': question, 'expected_id': target}).json()['id']
            assert a.post(f'{EVAL}/{other}/run').json()['passed'] == passed
        assert a.get(EVAL).json()['pass_rate'] == 66.7
        assert a.get(BASE).json()['usage']['calls'] == 3
        assert (
            a.put(BASE + f'/faqs/{ident}', json={'question': QUESTION, 'answer': '오후 2시입니다.'}).status_code
            == 200
        )
        assert a.get(EVAL).json()['checked'] == 0
        assert not a.post(url + '/run').json()['passed']
        assert a.delete(BASE + f'/faqs/{ident}').status_code == 200
        assert a.post(url + '/run').status_code == 409
        assert a.delete(url).status_code == 200


def test_declined_order_and_disabled_service_do_not_activate(tmp_path, monkeypatch):
    configure(monkeypatch)
    app = create_app(tmp_path, scheduler=False)
    with admin_client(app) as admin, join(app, 'alpha') as a:
        body = order(a)

        def reject(*args, **kwargs):
            return httpx.Response(400, json={'code': 'REJECT_CARD_COMPANY'})

        monkeypatch.setattr(billing.httpx, 'post', reject)
        assert a.post(ORDERS + '/confirm', json=body).json()['status'] == 'failed'
        assert a.get(BASE).json()['plan'] == 'free'
        assert a.post(ORDERS + '/confirm', json=body).status_code == 409
        newer = order(a)
        assert newer['orderId'] != body['orderId']
        limits(admin, a.get(BASE).json()['id'], enabled=False)
        assert a.post(ORDERS + '/confirm', json=newer).status_code == 401

"""Single-payment, 30-day passes. Never trust prices or payment status sent by a browser."""

import os
import secrets
import time

import httpx
from fastapi import HTTPException
from pydantic import Field

from workspaces import Form, digest

PLANS = {
    'free': {'name': '무료', 'amount': 0, 'hourly_limit': 60, 'monthly_limit': 100, 'budget_krw': 0},
    'starter': {'name': '스타터', 'amount': 9900, 'hourly_limit': 120, 'monthly_limit': 1000, 'budget_krw': 3000},
    'pro': {'name': '프로', 'amount': 29900, 'hourly_limit': 600, 'monthly_limit': 5000, 'budget_krw': 12000},
}
DURATION = 30 * 86400
TOSS = 'https://api.tosspayments.com/v1/payments'
ORDER_FIELDS = 'order_id,plan,amount,mode,status,created,valid_until'


def mode():
    value = os.getenv('QNA_TOSS_MODE', 'off')
    if (
        value in ('test', 'live')
        and os.getenv('TOSS_CLIENT_KEY', '').startswith(value + '_ck_')
        and os.getenv('TOSS_SECRET_KEY', '').startswith(value + '_sk_')
    ):
        return value
    return 'off'


def settings():
    current = mode()
    if current == 'off':
        raise HTTPException(503, '현재 결제 준비 중입니다. 청구되지 않았습니다.')
    return current, os.environ['TOSS_CLIENT_KEY'], os.environ['TOSS_SECRET_KEY']


def active_pass(db, wid):
    return db.execute(
        """SELECT order_id,plan,hourly_limit,monthly_limit,budget_krw,valid_until
        FROM api_orders WHERE workspace_id=? AND status='paid' AND mode='live' AND valid_until>?""",
        (wid, int(time.time())),
    ).fetchone()


def apply_limits(space, paid):
    data = dict(space)
    if paid:
        data.update({k: paid[k] for k in ('hourly_limit', 'monthly_limit', 'budget_krw')})
    return data


class Selection(Form):
    plan: str = Field(pattern='^(starter|pro)$')


class Confirmation(Form):
    orderId: str = Field(pattern='^qna_[a-f0-9]{32}$')
    paymentKey: str = Field(min_length=1, max_length=200)
    amount: int = Field(gt=0)


def provider(order, secret, payment_key=None):
    auth = (secret, '')
    try:
        if payment_key:
            response = httpx.post(
                TOSS + '/confirm',
                auth=auth,
                timeout=18,
                headers={'Idempotency-Key': order['order_id']},
                json={'orderId': order['order_id'], 'amount': order['amount'], 'paymentKey': payment_key},
            )
        else:
            response = httpx.get(TOSS + '/orders/' + order['order_id'], auth=auth, timeout=10)
        if response.status_code == 200:
            data = response.json()
            if isinstance(data, dict):
                return data
        if response.status_code in (400, 403, 404) and response.json().get('code') in (
            'REJECT_CARD_COMPANY',
            'INVALID_CARD_COMPANY',
            'EXCEED_MAX_CARD_INSTALLMENT_PLAN',
            'EXPIRED_PAYMENT',
        ):
            return {'rejected': True}
    except (httpx.HTTPError, ValueError, AttributeError):
        pass
    raise HTTPException(502, '승인 결과를 확인 중입니다. 다시 결제하지 말고 주문 내역에서 상태를 조회하세요.')


def settle(store, order, data):
    wid, oid = order['workspace_id'], order['order_id']
    if data.get('rejected') and order['status'] == 'confirming':
        status = 'failed'
    else:
        if (
            data.get('orderId') != oid
            or data.get('totalAmount') != order['amount']
            or data.get('currency') != 'KRW'
            or not isinstance(data.get('paymentKey'), str)
            or digest(data['paymentKey']) != order['payment_hash']
        ):
            raise HTTPException(502, '결제사 응답이 주문과 일치하지 않습니다. 주문 내역에서 상태를 확인하세요.')
        if data.get('status') == 'DONE' and data.get('balanceAmount') == order['amount']:
            status = 'paid' if order['mode'] == 'live' else 'tested'
        elif data.get('status') in ('CANCELED', 'PARTIAL_CANCELED'):
            status = 'canceled'
        elif data.get('status') in ('ABORTED', 'EXPIRED'):
            status = 'failed'
        else:
            raise HTTPException(409, '승인 결과가 아직 확정되지 않았습니다.')
    with store.transaction(True) as db:
        store.lock(db, wid)
        current = db.execute(
            'SELECT status FROM api_orders WHERE workspace_id=? AND order_id=?', (wid, oid)
        ).fetchone()['status']
        if current == 'confirming' or (current in ('paid', 'tested') and status == 'canceled'):
            expiry = int(time.time()) + DURATION if status == 'paid' else 0
            db.execute(
                'UPDATE api_orders SET status=?,valid_until=? WHERE workspace_id=? AND order_id=?',
                (status, expiry, wid, oid),
            )
        else:
            status = current
    return {'status': status}


def register_billing(app, store, session, lock_session):
    path = '/api/workspace/orders'
    with store.transaction() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS api_orders(
                order_id TEXT PRIMARY KEY,workspace_id INTEGER NOT NULL REFERENCES api_workspaces(id),
                plan TEXT NOT NULL,amount INTEGER NOT NULL,mode TEXT NOT NULL,
                hourly_limit INTEGER NOT NULL,monthly_limit INTEGER NOT NULL,budget_krw INTEGER NOT NULL,
                status TEXT NOT NULL,created BIGINT NOT NULL,valid_until BIGINT NOT NULL DEFAULT 0,
                payment_hash TEXT UNIQUE);
            CREATE INDEX IF NOT EXISTS api_order_owner ON api_orders(workspace_id,status,valid_until);
        """)

    @app.get('/api/workspace/plans')
    def plans():
        return {'plans': PLANS, 'mode': mode()}

    @app.get(path)
    def orders(s=session):
        with store.transaction() as db:
            return [
                dict(r)
                for r in db.execute(
                    f"""SELECT {ORDER_FIELDS} FROM api_orders
                WHERE workspace_id=? AND status NOT IN ('ready','replaced')
                ORDER BY created DESC LIMIT 30""",
                    (s['workspace_id'],),
                )
            ]

    @app.post(path, status_code=201)
    def create(data: Selection, s=session):
        env, client, _ = settings()
        wid = s['workspace_id']
        plan = PLANS[data.plan]
        stamp = int(time.time())
        with store.transaction(True) as db:
            lock_session(db, s)
            if active_pass(db, wid):
                raise HTTPException(409, '기존 이용권이 종료된 후 구매할 수 있습니다.')
            if db.execute(
                "SELECT 1 FROM api_orders WHERE workspace_id=? AND mode=? AND status='confirming'", (wid, env)
            ).fetchone():
                raise HTTPException(409, '진행 중인 주문의 승인 결과를 먼저 조회하세요.')
            previous = db.execute(
                """SELECT * FROM api_orders WHERE workspace_id=? AND mode=? AND status='ready'""", (wid, env)
            ).fetchone()
            if (
                previous
                and previous['created'] > stamp - 600
                and previous['plan'] == data.plan
                and previous['amount'] == plan['amount']
            ):
                oid = previous['order_id']
            else:
                count = db.execute(
                    'SELECT COUNT(*) FROM api_orders WHERE workspace_id=? AND created>?', (wid, stamp - 3600)
                ).fetchone()[0]
                if count >= 12:
                    raise HTTPException(429, '잠시 후 다시 시도하세요.')
                db.execute(
                    "UPDATE api_orders SET status='replaced' WHERE workspace_id=? AND status='ready'", (wid,)
                )
                oid = 'qna_' + secrets.token_hex(16)
                db.execute(
                    """INSERT INTO api_orders(order_id,workspace_id,plan,amount,mode,hourly_limit,
                                monthly_limit,budget_krw,status,created) VALUES(?,?,?,?,?,?,?,?,'ready',?)""",
                    (
                        oid,
                        wid,
                        data.plan,
                        plan['amount'],
                        env,
                        plan['hourly_limit'],
                        plan['monthly_limit'],
                        plan['budget_krw'],
                        stamp,
                    ),
                )
        return {
            'clientKey': client,
            'orderId': oid,
            'amount': plan['amount'],
            'orderName': '문의데스크 ' + plan['name'] + ' 30일 이용권',
            'mode': env,
        }

    @app.post(path + '/confirm')
    def confirm(data: Confirmation, s=session):
        env, _, secret = settings()
        wid = s['workspace_id']
        payment_hash = digest(data.paymentKey)
        with store.transaction(True) as db:
            lock_session(db, s)
            row = db.execute(
                'SELECT * FROM api_orders WHERE workspace_id=? AND order_id=? AND mode=?', (wid, data.orderId, env)
            ).fetchone()
            if not row:
                raise HTTPException(404, '주문을 찾을 수 없습니다.')
            if row['amount'] != data.amount or (row['payment_hash'] and row['payment_hash'] != payment_hash):
                raise HTTPException(409, '주문 정보가 일치하지 않습니다.')
            if row['status'] in ('paid', 'tested'):
                return {'status': row['status']}
            if row['status'] == 'confirming':
                raise HTTPException(409, '이미 승인 요청을 보냈습니다. 주문 내역에서 결과를 조회하세요.')
            if row['status'] != 'ready' or row['created'] < int(time.time()) - 1800 or active_pass(db, wid):
                raise HTTPException(409, '사용할 수 없는 주문입니다.')
            if db.execute('SELECT 1 FROM api_orders WHERE payment_hash=?', (payment_hash,)).fetchone():
                raise HTTPException(409, '이미 사용한 결제 정보입니다.')
            db.execute(
                "UPDATE api_orders SET status='confirming',payment_hash=? WHERE order_id=? AND workspace_id=?",
                (payment_hash, data.orderId, wid),
            )
        order = {**dict(row), 'status': 'confirming', 'payment_hash': payment_hash}
        return settle(store, order, provider(order, secret, data.paymentKey))

    def reconcile(oid, wid=None):
        env, _, secret = settings()
        with store.transaction() as db:
            order = db.execute(
                """SELECT * FROM api_orders WHERE order_id=? AND mode=?
                               AND status IN ('confirming','paid','tested')""",
                (oid, env),
            ).fetchone()
            if not order or (wid is not None and wid != order['workspace_id']):
                if wid is None:
                    return {'ok': True}
                raise HTTPException(404, '조회 가능한 주문을 찾을 수 없습니다.')
        return settle(store, order, provider(order, secret))

    @app.post(path + '/{oid}/refresh')
    def refresh(oid: str, s=session):
        return reconcile(oid, s['workspace_id'])

    @app.post('/api/workspace/toss/webhook')
    def webhook(data: dict):
        # A notification only triggers a server-to-server status lookup.
        body = data.get('data')
        if (
            data.get('eventType') == 'PAYMENT_STATUS_CHANGED'
            and isinstance(body, dict)
            and isinstance(body.get('orderId'), str)
        ):
            return reconcile(body['orderId'])
        return {'ok': True}

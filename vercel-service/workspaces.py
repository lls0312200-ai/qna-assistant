"""Self-service API workspaces. Desk users, demo data and sessions never authorize tenants."""

import hashlib
import json
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from decimal import ROUND_CEILING, Decimal

from fastapi import Depends, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from engine import dumps, now
from rag import redact
from security import hash_password, verify_password

COOKIE = 'qna_developer'
PREFIX = 'qna_live_'
SCALE = 10000  # Store integer units of 0.0001 KRW.
DEFAULT_RULES = {
    'tone': '정중하고 간결한 존댓말',
    'exception_policy': '승인된 자료로 확인할 수 없으면 담당자에게 문의하도록 안내합니다.',
}


def digest(secret):
    return hashlib.sha256(secret.encode()).hexdigest()


def period():
    return datetime.now(UTC).strftime('%Y-%m')


def denied():
    return HTTPException(401, '유효한 API 키가 필요합니다.', headers={'WWW-Authenticate': 'Bearer'})


def limited(detail, seconds):
    return HTTPException(429, detail, headers={'Retry-After': str(max(1, int(seconds)))})


def month_wait():
    current = datetime.now(UTC)
    end = datetime(current.year + current.month // 12, current.month % 12 + 1, 1, tzinfo=UTC)
    return int((end - current).total_seconds()) + 1


class WorkspaceStore:
    """Short write transactions lock one customer's row on PostgreSQL, never an AI call."""

    def __init__(self, runtime):
        self.store = runtime.store
        self.path = runtime.folder / 'api-workspaces.sqlite3'
        with closing(self.connect()) as db, db:
            if not self.store:
                db.execute('PRAGMA journal_mode=WAL')
            db.executescript("""
                CREATE TABLE IF NOT EXISTS api_workspaces(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                    username TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
                    rules TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 1,
                    enabled INTEGER NOT NULL DEFAULT 1, hourly_limit INTEGER NOT NULL DEFAULT 60,
                    monthly_limit INTEGER NOT NULL DEFAULT 100, budget_krw INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS api_sessions(
                    token_hash TEXT PRIMARY KEY, workspace_id INTEGER NOT NULL REFERENCES api_workspaces(id),
                    csrf TEXT NOT NULL, expires BIGINT NOT NULL);
                CREATE TABLE IF NOT EXISTS api_keys(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id INTEGER NOT NULL REFERENCES api_workspaces(id),
                    label TEXT NOT NULL, token_hash TEXT NOT NULL UNIQUE, suffix TEXT NOT NULL,
                    created_at TEXT NOT NULL, last_used TEXT, revoked_at TEXT);
                CREATE INDEX IF NOT EXISTS api_key_owner ON api_keys(workspace_id,revoked_at);
                CREATE TABLE IF NOT EXISTS api_faqs(
                    id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id INTEGER NOT NULL REFERENCES api_workspaces(id),
                    question TEXT NOT NULL, answer TEXT NOT NULL, category TEXT NOT NULL, source TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1, vector TEXT, model TEXT,
                    UNIQUE(workspace_id,question,category));
                CREATE TABLE IF NOT EXISTS api_months(
                    workspace_id INTEGER NOT NULL REFERENCES api_workspaces(id), month TEXT NOT NULL,
                    calls INTEGER NOT NULL DEFAULT 0, hour_id INTEGER NOT NULL DEFAULT 0,
                    hour_calls INTEGER NOT NULL DEFAULT 0, drafts INTEGER NOT NULL DEFAULT 0,
                    reviews INTEGER NOT NULL DEFAULT 0, failures INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(workspace_id,month));
                CREATE TABLE IF NOT EXISTS api_costs(
                    id TEXT PRIMARY KEY, workspace_id INTEGER NOT NULL REFERENCES api_workspaces(id),
                    month TEXT NOT NULL, kind TEXT NOT NULL, amount BIGINT NOT NULL, status TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL, output_tokens INTEGER NOT NULL, created_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS api_cost_owner ON api_costs(workspace_id,month);
                CREATE TABLE IF NOT EXISTS api_auth_windows(
                    bucket TEXT PRIMARY KEY, window_id INTEGER NOT NULL, attempts INTEGER NOT NULL);
            """)

    def connect(self):
        if self.store:
            return self.store.connect()
        db = sqlite3.connect(self.path, timeout=8)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        return db

    @contextmanager
    def transaction(self, write=False):
        with closing(self.connect()) as db, db:
            if write and not self.store:
                db.execute('BEGIN IMMEDIATE')
            yield db

    def lock(self, db, wid):
        suffix = ' FOR UPDATE' if self.store else ''
        row = db.execute('SELECT * FROM api_workspaces WHERE id=?' + suffix, (wid,)).fetchone()
        if not row:
            raise HTTPException(404, '고객사를 찾을 수 없습니다.')
        return row

    def check_auth_rate(self, request, action):
        address = request.client.host if request.client else 'local'
        if self.store:
            address = request.headers.get('x-vercel-forwarded-for', address).split(',')[0].strip()
        seconds, limit = (3600, 5) if action == 'register' else (300, 15)
        stamp = int(time.time())
        window = stamp - stamp % seconds
        with self.transaction(True) as db:
            db.execute('DELETE FROM api_auth_windows WHERE window_id<?', (stamp - 7200,))
            ok = db.execute(
                """
                INSERT INTO api_auth_windows VALUES(?,?,1)
                ON CONFLICT(bucket) DO UPDATE SET window_id=excluded.window_id,
                    attempts=CASE WHEN api_auth_windows.window_id=excluded.window_id
                             THEN api_auth_windows.attempts+1 ELSE 1 END
                WHERE api_auth_windows.window_id<>excluded.window_id OR api_auth_windows.attempts<?
                RETURNING attempts
            """,
                (digest(action + ':' + address), window, limit),
            ).fetchone()
            if not ok:
                raise limited('잠시 후 다시 시도하세요.', window + seconds - stamp)

    def token_owner(self, db, token_hash):
        key = db.execute(
            'SELECT workspace_id,id FROM api_keys WHERE token_hash=? AND revoked_at IS NULL', (token_hash,)
        ).fetchone()
        if not key:
            raise denied()
        space = self.lock(db, key['workspace_id'])
        # Rotation can commit while we wait for the row lock.
        if (
            not space['enabled']
            or not db.execute(
                'SELECT 1 FROM api_keys WHERE workspace_id=? AND id=? AND revoked_at IS NULL',
                (space['id'], key['id']),
            ).fetchone()
        ):
            raise denied()
        return space, key['id']

    def begin_call(self, token_hash):
        with self.transaction(True) as db:
            space, key_id = self.token_owner(db, token_hash)
            from billing import active_pass, apply_limits

            wid = space['id']
            paid = active_pass(db, wid)
            space = apply_limits(space, paid)
            month = paid['order_id'] if paid else period()
            retry = paid['valid_until'] - int(time.time()) if paid else month_wait()
            hour = int(time.time() // 3600)
            db.execute(
                'INSERT INTO api_months(workspace_id,month) VALUES(?,?) ON CONFLICT DO NOTHING', (wid, month)
            )
            row = db.execute('SELECT * FROM api_months WHERE workspace_id=? AND month=?', (wid, month)).fetchone()
            if row['calls'] >= space['monthly_limit']:
                raise limited('이용 기간의 API 호출 한도를 모두 사용했습니다.', retry)
            count = row['hour_calls'] if row['hour_id'] == hour else 0
            if count >= space['hourly_limit']:
                raise limited('시간당 API 호출 한도를 모두 사용했습니다.', (hour + 1) * 3600 - int(time.time()))
            db.execute(
                'UPDATE api_months SET calls=calls+1,hour_id=?,hour_calls=? WHERE workspace_id=? AND month=?',
                (hour, count + 1, wid, month),
            )
            db.execute('UPDATE api_keys SET last_used=? WHERE workspace_id=? AND id=?', (now(), wid, key_id))
            return dict(space), month

    def references(self, wid, category):
        # Fetch the text without holding the quota lock. Vectors are only needed for AI searches.
        with self.transaction() as db:
            rows = db.execute(
                """SELECT id,question,answer,category,source,version FROM api_faqs
                                 WHERE workspace_id=? AND (?='' OR category=?) ORDER BY id""",
                (wid, category, category),
            )
            return [{**dict(r), 'auto_allowed': False} for r in rows]

    def finish_call(self, space, month, token_hash, status):
        with self.transaction(True) as db:
            row = self.lock(db, space['id'])
            valid = (
                row['enabled']
                and db.execute(
                    'SELECT 1 FROM api_keys WHERE workspace_id=? AND token_hash=? AND revoked_at IS NULL',
                    (space['id'], token_hash),
                ).fetchone()
            )
            changed = row['revision'] != space['revision']
            if not valid or changed:
                status = 'error'
            db.execute(
                """UPDATE api_months SET drafts=drafts+?,reviews=reviews+?,failures=failures+?
                          WHERE workspace_id=? AND month=?""",
                (
                    int(status == 'draft'),
                    int(status == 'needs_review'),
                    int(status == 'error'),
                    space['id'],
                    month,
                ),
            )
        if not valid:
            raise denied()
        if changed:
            raise HTTPException(409, 'FAQ 또는 답변 규칙이 변경되었습니다. 다시 요청하세요.')

    def meter(self, wid, month, token_hash, settings):
        def budget(stage, kind, usage):
            in_rate = (
                settings.get('embedding_token_krw', 0.0001)
                if kind == 'embedding'
                else settings.get('input_token_krw', 0.002)
            )
            amount = usage['input_tokens'] * Decimal(str(in_rate)) + usage['output_tokens'] * Decimal(
                str(settings.get('output_token_krw', 0.01))
            )
            units = int((amount * SCALE).to_integral_value(rounding=ROUND_CEILING))
            ident = usage['reservation_id']
            with self.transaction(True) as db:
                if stage == 'reserve':
                    space, _ = self.token_owner(db, token_hash)
                    if space['id'] != wid:
                        raise denied()
                    from billing import active_pass, apply_limits

                    paid = active_pass(db, wid)
                    if (paid['order_id'] if paid else period()) != month:
                        raise HTTPException(409, '이용 기간이 변경되었습니다. 다시 요청하세요.')
                    space = apply_limits(space, paid)
                    spent = db.execute(
                        'SELECT COALESCE(SUM(amount),0) FROM api_costs WHERE workspace_id=? AND month=?',
                        (wid, month),
                    ).fetchone()[0]
                    if spent + units > space['budget_krw'] * SCALE:
                        retry = paid['valid_until'] - int(time.time()) if paid else month_wait()
                        raise limited('AI 예산이 부족합니다. 한도를 확인해 주세요.', retry)
                    db.execute(
                        'INSERT INTO api_costs VALUES(?,?,?,?,?,?,?,?,?)',
                        (
                            ident,
                            wid,
                            month,
                            kind,
                            units,
                            'reserved',
                            usage['input_tokens'],
                            usage['output_tokens'],
                            now(),
                        ),
                    )
                elif stage == 'settle':
                    db.execute(
                        """UPDATE api_costs SET amount=?,input_tokens=?,output_tokens=?,status='settled'
                                  WHERE id=? AND workspace_id=? AND status='reserved'""",
                        (units, usage['input_tokens'], usage['output_tokens'], ident, wid),
                    )
                else:
                    db.execute(
                        "UPDATE api_costs SET status='uncertain' WHERE id=? AND workspace_id=? AND status='reserved'",
                        (ident, wid),
                    )

        return budget

    def summaries(self, db, wid=None):
        # One query for the admin dashboard. Customer requests always include their session's workspace ID.
        month, hour = period(), int(time.time() // 3600)
        scope = 'WHERE w.id=?' if wid is not None else ''
        rows = db.execute(
            f"""
            SELECT w.id,w.name,w.username,w.monthly_limit,w.hourly_limit,w.budget_krw,w.enabled,
                   m.calls,m.hour_id,m.hour_calls,m.drafts,m.reviews,m.failures,
                   p.plan,p.valid_until,p.hourly_limit AS paid_hourly,p.monthly_limit AS paid_monthly,
                   p.budget_krw AS paid_budget,
                   COALESCE(SUM(c.amount),0) AS amount,
                   SUM(CASE WHEN c.status <> 'settled' THEN c.amount ELSE 0 END) AS pending,
                   SUM(CASE WHEN c.status = 'settled' THEN c.input_tokens+c.output_tokens ELSE 0 END) AS tokens
            FROM api_workspaces w
            LEFT JOIN api_orders p ON p.workspace_id=w.id AND p.mode='live' AND p.status='paid' AND p.valid_until>?
            LEFT JOIN api_months m ON m.workspace_id=w.id AND m.month=COALESCE(p.order_id,?)
            LEFT JOIN api_costs c ON c.workspace_id=w.id AND c.month=COALESCE(p.order_id,?)
            {scope}
            GROUP BY w.id,w.name,w.username,w.monthly_limit,w.hourly_limit,w.budget_krw,w.enabled,
                     m.calls,m.hour_id,m.hour_calls,m.drafts,m.reviews,m.failures,
                     p.plan,p.valid_until,p.hourly_limit,p.monthly_limit,p.budget_krw
            ORDER BY w.id DESC
            """,
            (int(time.time()), month, month) + ((wid,) if wid is not None else ()),
        )
        return [
            {
                **{k: row[k] for k in ('id', 'name', 'username')},
                'base_limits': {k: row[k] for k in ('monthly_limit', 'hourly_limit', 'budget_krw')},
                'hourly_limit': row['paid_hourly'] if row['plan'] else row['hourly_limit'],
                'monthly_limit': row['paid_monthly'] if row['plan'] else row['monthly_limit'],
                'budget_krw': row['paid_budget'] if row['plan'] else row['budget_krw'],
                'plan': row['plan']
                or (
                    'free'
                    if (row['monthly_limit'], row['hourly_limit'], row['budget_krw']) == (100, 60, 0)
                    else 'custom'
                ),
                'valid_until': row['valid_until'],
                'enabled': bool(row['enabled']),
                'usage': {
                    'month': month,
                    'calls': row['calls'] or 0,
                    'hour_calls': row['hour_calls'] if row['hour_id'] == hour else 0,
                    'drafts': row['drafts'] or 0,
                    'reviews': row['reviews'] or 0,
                    'failures': row['failures'] or 0,
                    'tokens': int(row['tokens']),
                    'estimated_krw': float(row['amount']) / SCALE,
                    'pending_krw': float(row['pending']) / SCALE,
                },
            }
            for row in rows
        ]


class Form(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True, strict=True)


class KeyForm(Form):
    label: str = Field(min_length=1, max_length=40)


class Rules(Form):
    tone: str = Field(min_length=1, max_length=500)
    exception_policy: str = Field(min_length=1, max_length=500)


class FAQ(Form):
    question: str = Field(min_length=2, max_length=500)
    answer: str = Field(min_length=1, max_length=3000)
    category: str = Field(default='', max_length=80)
    source: str = Field(default='직접 등록', min_length=1, max_length=200)


class Limits(Form):
    enabled: bool
    hourly_limit: int = Field(ge=1, le=100000)
    monthly_limit: int = Field(ge=1, le=10000000)
    budget_krw: int = Field(ge=0, le=1000000)


def register_workspaces(app, runtime, admin, root):
    store = WorkspaceStore(runtime)
    runtime.workspaces = store
    base = '/api/workspace'
    admin_session = Depends(admin)

    @app.get('/developers', include_in_schema=False)
    def console():
        return FileResponse(root / 'static' / 'developers.html', headers={'Cache-Control': 'no-store'})

    @app.get('/admin/workspaces', include_in_schema=False)
    def management(user=admin_session):
        return console()

    def client_session(request: Request):
        token_hash = digest(request.cookies.get(COOKIE, ''))
        with store.transaction() as db:
            row = db.execute(
                """SELECT s.* FROM api_sessions s JOIN api_workspaces w ON w.id=s.workspace_id
                                WHERE token_hash=? AND expires>? AND w.enabled=1""",
                (token_hash, int(time.time())),
            ).fetchone()
        if not row:
            raise HTTPException(401, 'API 고객사 계정으로 로그인해 주세요.')
        if request.method != 'GET' and not secrets.compare_digest(
            request.headers.get('X-CSRF-Token', '').encode(), row['csrf'].encode()
        ):
            raise HTTPException(403, '인증 정보가 변경되었습니다. 새로고침해 주세요.')
        return row

    workspace_session = Depends(client_session)

    def account(data):
        username, password = data.get('username'), data.get('password')
        if not isinstance(username, str) or not isinstance(password, str):
            raise HTTPException(422, '아이디와 비밀번호를 입력해 주세요.')
        username = username.strip().casefold()
        if not 2 <= len(username) <= 64 or any(c.isspace() for c in username) or not 10 <= len(password) <= 128:
            raise HTTPException(422, '아이디는 공백 없이 2~64자, 비밀번호는 10~128자로 입력하세요.')
        return username, password

    def create_session(db, wid):
        token = secrets.token_urlsafe(32)
        db.execute('DELETE FROM api_sessions WHERE expires<=?', (int(time.time()),))
        db.execute(
            'INSERT INTO api_sessions VALUES(?,?,?,?)',
            (digest(token), wid, secrets.token_urlsafe(32), int(time.time()) + 28800),
        )
        response = JSONResponse({'ok': True})
        response.set_cookie(
            COOKIE, token, max_age=28800, httponly=True, secure=bool(runtime.store), samesite='strict', path=base
        )
        return response

    @app.post(base + '/register')
    def register(request: Request, data: dict):
        username, password = account(data)
        name = data.get('name')
        if (
            not isinstance(name, str)
            or not 1 <= len(name.strip()) <= 60
            or set(data) - {'name', 'username', 'password'}
        ):
            raise HTTPException(422, '회사명은 1~60자로 입력하세요.')
        store.check_auth_rate(request, 'register')
        hashed = hash_password(password)
        with store.transaction(True) as db:
            row = db.execute(
                """INSERT INTO api_workspaces(name,username,password_hash,rules,created_at)
                                VALUES(?,?,?,?,?) ON CONFLICT(username) DO NOTHING RETURNING id""",
                (name.strip(), username, hashed, dumps(DEFAULT_RULES), now()),
            ).fetchone()
            if not row:
                raise HTTPException(409, '이미 사용 중인 아이디입니다.')
            return create_session(db, row['id'])

    @app.post(base + '/login')
    def login(request: Request, data: dict):
        username, password = account(data)
        store.check_auth_rate(request, 'login')
        with store.transaction() as db:
            row = db.execute(
                'SELECT id,password_hash FROM api_workspaces WHERE username=? AND enabled=1', (username,)
            ).fetchone()
        if not row or not verify_password(password, row['password_hash']):
            raise HTTPException(401, '계정 정보 또는 이용 상태를 확인하세요.')
        with store.transaction(True) as db:
            if not store.lock(db, row['id'])['enabled']:
                raise HTTPException(403, '이용이 중지된 고객사입니다.')
            return create_session(db, row['id'])

    @app.post(base + '/logout')
    def logout(s=workspace_session):
        with store.transaction(True) as db:
            db.execute('DELETE FROM api_sessions WHERE token_hash=?', (s['token_hash'],))
        response = JSONResponse({'ok': True})
        response.delete_cookie(COOKIE, path=base)
        return response

    def lock_session(db, session):
        wid = session['workspace_id']
        space = store.lock(db, wid)
        if (
            not space['enabled']
            or not db.execute(
                'SELECT 1 FROM api_sessions WHERE workspace_id=? AND token_hash=? AND expires>?',
                (wid, session['token_hash'], int(time.time())),
            ).fetchone()
        ):
            raise HTTPException(401, 'API 고객사 계정으로 다시 로그인해 주세요.')

    from billing import register_billing
    from workspace_quality import register_quality

    register_billing(app, store, workspace_session, lock_session)
    register_quality(app, runtime, workspace_session, lock_session)

    @app.get('/developers/docs', include_in_schema=False)
    def docs():
        return FileResponse(root / 'static' / 'api-docs.html')

    @app.get('/developers/plans', include_in_schema=False)
    def pricing():
        return FileResponse(root / 'static' / 'plans.html', headers={'Cache-Control': 'no-store'})

    @app.get(base)
    def me(s=workspace_session):
        wid = s['workspace_id']
        with store.transaction() as db:
            space = db.execute('SELECT rules FROM api_workspaces WHERE id=?', (wid,)).fetchone()
            keys = db.execute(
                """SELECT id,label,suffix,created_at,last_used FROM api_keys
                                 WHERE workspace_id=? AND revoked_at IS NULL ORDER BY id DESC""",
                (wid,),
            )
            faqs = db.execute(
                """SELECT id,question,answer,source,category,version FROM api_faqs
                                 WHERE workspace_id=? ORDER BY id DESC""",
                (wid,),
            )
            return {
                **store.summaries(db, wid)[0],
                'csrf': s['csrf'],
                'rules': json.loads(space['rules']),
                'keys': [dict(k) for k in keys],
                'faqs': [dict(f) for f in faqs],
            }

    def issue(db, wid, label):
        token = PREFIX + secrets.token_urlsafe(32)
        key = db.execute(
            """INSERT INTO api_keys(workspace_id,label,token_hash,suffix,created_at)
                            VALUES(?,?,?,?,?) RETURNING id""",
            (wid, label, digest(token), token[-4:], now()),
        ).fetchone()
        return {'id': key['id'], 'key': token}

    @app.post(base + '/keys', status_code=201)
    def new_key(data: KeyForm, s=workspace_session):
        wid = s['workspace_id']
        with store.transaction(True) as db:
            lock_session(db, s)
            if (
                db.execute(
                    'SELECT count(*) FROM api_keys WHERE workspace_id=? AND revoked_at IS NULL', (wid,)
                ).fetchone()[0]
                >= 5
            ):
                raise HTTPException(409, '활성 키는 최대 5개입니다. 사용하지 않는 키를 폐기하세요.')
            return issue(db, wid, data.label)

    @app.delete(base + '/keys/{key_id}')
    @app.post(base + '/keys/{key_id}/rotate')
    def replace_key(request: Request, key_id: int, s=workspace_session):
        wid = s['workspace_id']
        with store.transaction(True) as db:
            lock_session(db, s)
            old = db.execute(
                """UPDATE api_keys SET revoked_at=? WHERE workspace_id=? AND id=?
                                AND revoked_at IS NULL RETURNING label""",
                (now(), wid, key_id),
            ).fetchone()
            if not old:
                raise HTTPException(404, '활성 키를 찾을 수 없습니다.')
            return issue(db, wid, old['label']) if request.method == 'POST' else {'ok': True}

    @app.put(base + '/rules')
    def rules(data: Rules, s=workspace_session):
        with store.transaction(True) as db:
            lock_session(db, s)
            db.execute(
                'UPDATE api_workspaces SET rules=?, revision=revision+1 WHERE id=?',
                (dumps(data.model_dump()), s['workspace_id']),
            )
        return {'ok': True}

    @app.post(base + '/faqs', status_code=201)
    @app.put(base + '/faqs/{faq_id}')
    def save_faq(data: FAQ, request: Request, faq_id: int | None = None, s=workspace_session):
        wid = s['workspace_id']
        values = tuple(redact(v) for v in (data.question, data.answer, data.category, data.source))
        with store.transaction(True) as db:
            lock_session(db, s)
            if request.method == 'POST':
                if db.execute('SELECT count(*) FROM api_faqs WHERE workspace_id=?', (wid,)).fetchone()[0] >= 300:
                    raise HTTPException(409, '고객사당 FAQ를 최대 300개까지 등록할 수 있습니다.')
                row = db.execute(
                    """INSERT INTO api_faqs(workspace_id,question,answer,category,source)
                                    VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING id""",
                    (wid, *values),
                ).fetchone()
                if not row:
                    raise HTTPException(409, '같은 분류에 이미 등록된 질문입니다.')
            else:
                if db.execute(
                    'SELECT 1 FROM api_faqs WHERE workspace_id=? AND question=? AND category=? AND id<>?',
                    (wid, values[0], values[2], faq_id),
                ).fetchone():
                    raise HTTPException(409, '같은 분류에 이미 등록된 질문입니다.')
                row = db.execute(
                    """UPDATE api_faqs SET question=?,answer=?,category=?,source=?,
                                    vector=NULL,model=NULL,version=version+1 WHERE workspace_id=? AND id=? RETURNING id""",
                    (*values, wid, faq_id),
                ).fetchone()
                if not row:
                    raise HTTPException(404, 'FAQ를 찾을 수 없습니다.')
            db.execute('UPDATE api_workspaces SET revision=revision+1 WHERE id=?', (wid,))
            return {'id': row['id']}

    @app.delete(base + '/faqs/{faq_id}')
    def delete_faq(faq_id: int, s=workspace_session):
        wid = s['workspace_id']
        with store.transaction(True) as db:
            lock_session(db, s)
            if not db.execute(
                'DELETE FROM api_faqs WHERE workspace_id=? AND id=? RETURNING id', (wid, faq_id)
            ).fetchone():
                raise HTTPException(404, 'FAQ를 찾을 수 없습니다.')
            db.execute('UPDATE api_workspaces SET revision=revision+1 WHERE id=?', (wid,))
        return {'ok': True}

    @app.get('/api/admin/workspaces')
    def customers(user=admin_session):
        with store.transaction() as db:
            return store.summaries(db)

    @app.put('/api/admin/workspaces/{wid}')
    def set_limits(wid: int, data: Limits, user=admin_session):
        with store.transaction(True) as db:
            store.lock(db, wid)
            db.execute(
                """UPDATE api_workspaces SET enabled=?,hourly_limit=?,monthly_limit=?,budget_krw=?
                          WHERE id=?""",
                (int(data.enabled), data.hourly_limit, data.monthly_limit, data.budget_krw, wid),
            )
            if not data.enabled:
                db.execute('DELETE FROM api_sessions WHERE workspace_id=?', (wid,))
        runtime.audit(user['username'], 'workspace.limits', wid, data.model_dump_json())
        return {'ok': True}

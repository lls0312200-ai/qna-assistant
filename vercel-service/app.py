"""Local-only Q&A application. Run through run.py (one worker)."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import smtplib
import sqlite3
import ssl
import time
import zipfile
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import urlsplit

from cryptography.fernet import Fernet, InvalidToken
import base64
from fastapi import FastAPI, Request, HTTPException, Depends
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool
from starlette.middleware.trustedhost import TrustedHostMiddleware

from engine import Engine
from rag import AIClient, blocked_reason
from security import hash_password, verify_password, load_master_key, encrypt_secret, decrypt_secret

ROOT = Path(__file__).resolve().parent
COOKIE = 'qna_session'
SAFE = {'GET', 'HEAD', 'OPTIONS'}


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def default_data_dir():
    return Path(os.environ.get('QNA_DATA_DIR') or str(Path(os.environ.get('LOCALAPPDATA', str(Path.home() / '.local' / 'share'))) / 'QnaAssistant'))


class Runtime:
    def __init__(self, folder, store=None, master_key=None):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self.store = store
        self.key = master_key if master_key is not None else load_master_key(self.folder)
        self.engine = Engine(self.folder, store=store, key=self.key)
        self.login_attempts = {}
        self.started = utcnow()
        self.scheduler_error = ''
        self.last_backup = ''
        self.public_url = ''
        with contextlib.closing(self.engine.connect()) as db, db:
            identity = store.identity if store else 'INTEGER PRIMARY KEY'
            db.executescript(f'''
                CREATE TABLE IF NOT EXISTS users(id {identity},username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,role TEXT NOT NULL,active INTEGER NOT NULL DEFAULT 1,created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS sessions(token_hash TEXT PRIMARY KEY,user_id INTEGER NOT NULL,
                    csrf TEXT NOT NULL,expires REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS usage(id TEXT PRIMARY KEY,month TEXT NOT NULL,kind TEXT NOT NULL,
                    amount REAL NOT NULL,status TEXT NOT NULL,input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,created_at TEXT NOT NULL);
            ''')
            if store:
                db.execute('CREATE TABLE IF NOT EXISTS login_attempts (address TEXT PRIMARY KEY, attempts INTEGER NOT NULL, expires DOUBLE PRECISION NOT NULL)')
        self.configure_ai()

    def audit(self, actor, action, target='', detail=''):
        with contextlib.closing(self.engine.connect()) as db, db:
            db.execute('INSERT INTO audit(actor,action,target,detail,created_at) VALUES(?,?,?,?,?)',
                       (actor, action, str(target), detail, utcnow()))

    def internal_settings(self, values):
        with self.engine.lock, contextlib.closing(self.engine.connect()) as db, db:
            current = self.engine.settings()
            current.update(values)
            db.execute('UPDATE settings SET data=? WHERE id=1', (json.dumps(current, ensure_ascii=False),))

    def configure_ai(self, settings=None):
        settings = self.engine.settings() if settings is None else settings
        ai = self.provider(settings, self.budget)
        self.engine.ai = ai
        self.engine.rag.ai = ai

    def provider(self, settings, budget):
        encrypted = settings.get('api_key_encrypted', '')
        key = decrypt_secret(encrypted, self.key) if encrypted else ''
        # Environment key is used only when explicitly enabled; a demo does not spend by accident.
        if settings.get('use_environment_key'):
            key = os.environ.get('OPENAI_API_KEY', '')
        return AIClient(key, budget, settings.get('model', 'gpt-4.1-mini'),
                        settings.get('embedding_model', 'text-embedding-3-small')) if key else None

    def refresh_hosted_settings(self):
        settings = self.engine.settings()
        self.scheduler_error = settings.get('scheduler_error', '')
        self.configure_ai(settings)

    def budget(self, stage, kind, usage):
        ident = str(usage['reservation_id'])
        input_tokens = int(usage.get('input_tokens', 0))
        output_tokens = int(usage.get('output_tokens', 0))
        with self.engine.lock, contextlib.closing(self.engine.connect()) as db, db:
            settings = self.engine.settings()
            in_rate = float(settings.get('embedding_token_krw', .0001) if kind in ('embed', 'embedding')
                            else settings.get('input_token_krw', .002))
            out_rate = float(settings.get('output_token_krw', .01))
            amount = input_tokens * in_rate + output_tokens * out_rate
            month = utcnow()[:7]
            if stage == 'reserve':
                total = db.execute('SELECT COALESCE(SUM(amount),0) FROM usage WHERE month=?', (month,)).fetchone()[0]
                if total + amount > float(settings.get('budget_krw', 30000)):
                    raise ValueError('이번 달 AI 추정 예산을 초과합니다. 수동 답변은 계속 사용할 수 있습니다.')
                db.execute('INSERT INTO usage VALUES(?,?,?,?,?,?,?,?)',
                           (ident, month, kind, amount, 'reserved', input_tokens, output_tokens, utcnow()))
            elif stage == 'settle':
                db.execute('UPDATE usage SET amount=?,status=?,input_tokens=?,output_tokens=? WHERE id=?',
                           (amount, 'settled', input_tokens, output_tokens, ident))
            elif stage == 'fail':
                if usage.get('uncertain', True):
                    db.execute("UPDATE usage SET status='uncertain' WHERE id=?", (ident,))
                else:
                    db.execute("UPDATE usage SET amount=0,status='released' WHERE id=?", (ident,))

    def usage_summary(self):
        with contextlib.closing(self.engine.connect()) as db, db:
            amount = db.execute('SELECT COALESCE(SUM(amount),0) FROM usage WHERE month=?', (utcnow()[:7],)).fetchone()[0]
        budget = float(self.engine.settings().get('budget_krw', 30000))
        return {'estimated_krw': round(amount, 3), 'budget_krw': budget,
                'warning': amount >= budget * .8, 'basis': '설정한 보수적 단가로 계산한 추정값 · 실제 청구액과 다를 수 있음'}

    def safe_settings(self):
        values = {k: v for k, v in self.engine.settings().items()
                  if not any(word in k.lower() for word in ('password', 'secret', 'encrypted', 'api_key', 'token'))}
        values.update(api_configured=self.engine.ai is not None,
                      smtp_configured=bool(values.get('smtp_host') and values.get('smtp_to')),
                      data_dir='Neon PostgreSQL' if self.store else str(self.folder), mode='demo',
                      external_unavailable_reason='사용자 요청에 따라 모의 게시판만 지원합니다. 실제 사이트가 준비되면 전용 연결 모듈을 추가합니다.',
                      usage=self.usage_summary(), ai_mode='openai' if self.engine.ai else 'demo',
                      scheduler_error=self.scheduler_error)
        if self.store:
            values.update(hosted=True, poll_seconds=86400)
        return values

    def backup(self, actor='system'):
        if self.store:
            raise ValueError('호스팅 데이터 백업은 Neon에서 관리합니다.')
        backups = self.folder / 'backups'
        backups.mkdir(exist_ok=True)
        name = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S') + '-' + secrets.token_hex(3) + '.qbackup'
        buffer = io.BytesIO()
        with self.engine.lock, zipfile.ZipFile(buffer, 'w', zipfile.ZIP_DEFLATED) as archive:
            # sqlite backup API yields a consistent image even in WAL mode.
            for path in (self.engine.db_path, self.folder / 'vectors.sqlite'):
                if not Path(path).exists():
                    continue
                snapshot = self.folder / ('.snapshot-' + secrets.token_hex(8))
                try:
                    with contextlib.closing(sqlite3.connect(path)) as source, contextlib.closing(sqlite3.connect(snapshot)) as target:
                        source.backup(target)
                    archive.writestr('app.sqlite' if Path(path) == Path(self.engine.db_path) else 'vectors.sqlite', snapshot.read_bytes())
                finally:
                    snapshot.unlink(missing_ok=True)
        (backups / name).write_bytes(Fernet(base64.urlsafe_b64encode(self.key)).encrypt(buffer.getvalue()))
        self.audit(actor, 'backup', name)
        self.last_backup = utcnow()[:10]
        return {'filename': name}

    def restore(self, name, actor):
        if self.store:
            raise ValueError('호스팅 데이터 복구는 Neon에서 관리합니다.')
        if not name or Path(name).name != name or not name.endswith('.qbackup'):
            raise ValueError('올바른 백업 파일 이름을 선택하세요.')
        path = self.folder / 'backups' / name
        if not path.is_file():
            raise LookupError('백업을 찾을 수 없습니다.')
        try:
            content = Fernet(base64.urlsafe_b64encode(self.key)).decrypt(path.read_bytes())
            archive = zipfile.ZipFile(io.BytesIO(content))
            restored = archive.read('app.sqlite')
        except (InvalidToken, KeyError, zipfile.BadZipFile):
            raise ValueError('이 설치본에서 만든 정상 백업이 아닙니다.') from None
        # No paths from an archive are extracted. Only fixed database images are accepted.
        with self.engine.lock:
            self.backup(actor)
            with contextlib.closing(self.engine.connect()) as db, db:
                deleted = [dict(r) for r in db.execute('SELECT * FROM deleted_items')]
                # Password and usage records must never roll back with a content restore.
                current_users = [dict(r) for r in db.execute('SELECT * FROM users')]
                current_usage = [dict(r) for r in db.execute('SELECT * FROM usage')]
                sequences = {r['name']: r['seq'] for r in db.execute('SELECT * FROM sqlite_sequence')}
            snapshot = self.folder / ('.restore-' + secrets.token_hex(8))
            try:
                snapshot.write_bytes(restored)
                with contextlib.closing(sqlite3.connect(snapshot)) as source:
                    if source.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
                        raise ValueError('백업 데이터 무결성 검사에 실패했습니다.')
                    with contextlib.closing(self.engine.connect()) as target:
                        source.backup(target)
                with contextlib.closing(self.engine.connect()) as db, db:
                    db.execute('DELETE FROM sessions')
                    db.execute('DELETE FROM users')
                    for row in current_users:
                        db.execute('INSERT INTO users(id,username,password_hash,role,active,created_at) VALUES(?,?,?,?,?,?)', tuple(row[k] for k in ('id','username','password_hash','role','active','created_at')))
                    for row in current_usage:
                        db.execute('INSERT OR REPLACE INTO usage(id,month,kind,amount,status,input_tokens,output_tokens,created_at) VALUES(?,?,?,?,?,?,?,?)', tuple(row[k] for k in ('id','month','kind','amount','status','input_tokens','output_tokens','created_at')))
                    for table, number in sequences.items():
                        existing = db.execute('SELECT seq FROM sqlite_sequence WHERE name=?', (table,)).fetchone()
                        if existing:
                            db.execute('UPDATE sqlite_sequence SET seq=MAX(seq,?) WHERE name=?', (number, table))
                        else:
                            db.execute('INSERT INTO sqlite_sequence(name,seq) VALUES(?,?)', (table, number))
                self.internal_settings({'auto_enabled': False, 'evaluation_passed': False})
                # Apply privacy changes with offline indexing: a paid API outage must not undo deletion.
                self.engine.ai = self.engine.rag.ai = None
                self.engine.apply_tombstones(deleted)
                self.configure_ai()
                self.audit(actor, 'restore', name, '자동 모드 중단, 현재 사용자/사용량/삭제 기록 유지, 세션 종료')
            finally:
                snapshot.unlink(missing_ok=True)
        return {'restored': True, 'message': '복구했습니다. 다시 로그인하세요. 자동 모드는 꺼져 있습니다.'}

    def mail_connection(self, settings):
        host = str(settings.get('smtp_host', '')).strip()
        if not host or not settings.get('smtp_to'):
            raise ValueError('SMTP 발송 서버와 수신자를 먼저 설정하세요.')
        port = int(settings.get('smtp_port', 587))
        client = smtplib.SMTP_SSL(host, port, timeout=10, context=ssl.create_default_context()) if port == 465 else smtplib.SMTP(host, port, timeout=10)
        try:
            if port != 465:
                client.starttls(context=ssl.create_default_context())
            if settings.get('smtp_user'):
                encrypted = settings.get('smtp_password_encrypted', '')
                client.login(settings['smtp_user'], decrypt_secret(encrypted, self.key) if encrypted else '')
        except Exception:
            client.close()
            raise
        return client

    def email_message(self, settings, subject, text, ident):
        message = EmailMessage()
        message['From'] = settings.get('smtp_from') or settings.get('smtp_user')
        message['To'] = settings.get('smtp_to')
        message['Subject'] = subject
        message['Message-ID'] = f'<qna-{ident}@localhost>'
        message.set_content(text)
        return message

    def notification_text(self, settings, row):
        """New-inquiry mail: number, category, time and a sign-in link. Customer text is never included."""
        base = str(settings.get('smtp_app_url') or self.public_url or '').rstrip('/')
        received = ''
        try:
            stamp = datetime.fromisoformat(str(row.get('question_created_at') or ''))
            received = stamp.astimezone(timezone(timedelta(hours=9))).strftime('%Y-%m-%d %H:%M (한국 시간)')
        except ValueError:
            pass
        lines = ['MORU 고객센터에 담당자 검토가 필요한 새 문의가 접수되었습니다.', '',
                 f"문의 번호: #{row['question_id']}"]
        if row.get('category'):
            lines.append(f"분류: {row['category']}")
        if received:
            lines.append(f'접수 시각: {received}')
        if base:
            lines.append(f"바로 가기: {base}/#questions/{row['question_id']}?channel=customer")
        lines += ['', '고객이 작성한 원문은 메일에 포함하지 않습니다. 문의데스크에 로그인해 확인해 주세요.']
        subject = f"[문의데스크] 새 고객 문의 #{row['question_id']}" + (f" · {row['category']}" if row.get('category') else '')
        return subject, '\n'.join(lines)

    def process_notifications(self, limit=10):
        settings = self.engine.settings()
        if not settings.get('smtp_host') or not settings.get('smtp_to'):
            return {'sent': 0, 'failed': 0, 'skipped': 0, 'configured': False}
        now = utcnow()
        stale = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
        with contextlib.closing(self.engine.connect()) as db, db:
            # Inquiries already answered need no mail, and a backlog from before SMTP setup is not sent in a burst.
            skipped = db.execute("""UPDATE notifications SET status='skipped',next_attempt=NULL,last_error='이미 처리한 문의'
                WHERE status IN ('pending','retry','unconfigured') AND question_id IN
                (SELECT id FROM questions WHERE status IN ('posted','external'))""").rowcount
            skipped += db.execute("""UPDATE notifications SET status='skipped',next_attempt=NULL,last_error='24시간이 지난 알림'
                WHERE status IN ('pending','unconfigured') AND created_at<?""", (stale,)).rowcount
            rows = [dict(r) for r in db.execute("""SELECT n.*, q.category, q.created_at AS question_created_at
                FROM notifications AS n LEFT JOIN questions AS q ON q.id=n.question_id
                WHERE n.status IN ('pending','retry','unconfigured') AND (n.next_attempt IS NULL OR n.next_attempt<=?)
                ORDER BY n.id LIMIT ?""", (now, int(limit)))]
        sent = failed = 0
        for row in rows:
            attempts = int(row.get('attempts', 0)) + 1
            with contextlib.closing(self.engine.connect()) as db, db:
                # Claiming the row first keeps two function instances from mailing the same inquiry.
                claimed = db.execute("UPDATE notifications SET status='sending',attempts=? WHERE id=? AND status IN ('pending','retry','unconfigured')",
                                     (attempts, row['id'])).rowcount
            if claimed != 1:
                continue
            client = None
            started_data = False
            try:
                client = self.mail_connection(settings)
                subject, text = self.notification_text(settings, row)
                msg = self.email_message(settings, subject, text, row['id'])
                started_data = True
                client.send_message(msg)
                status, error, delay = 'sent', '', None
                sent += 1
            except Exception:
                status = 'confirm' if started_data else ('failed' if attempts >= 4 else 'retry')
                error = '전송 결과 확인 필요' if started_data else '메일 연결·인증 실패. SMTP 설정을 확인하세요.'
                delay = (datetime.now(timezone.utc) + timedelta(minutes=(1, 5, 15)[min(attempts-1, 2)])).isoformat()
                failed += 1
            finally:
                if client:
                    with contextlib.suppress(Exception):
                        client.quit()
            with contextlib.closing(self.engine.connect()) as db, db:
                db.execute("UPDATE notifications SET status=?,last_error=?,next_attempt=? WHERE id=? AND status='sending'",
                           (status, error, delay, row['id']))
        return {'sent': sent, 'failed': failed, 'skipped': skipped, 'configured': True}

    def housekeeping(self):
        today = utcnow()[:10]
        if not self.store and self.last_backup == today:
            return
        if not self.store:
            self.backup()
            cutoff = datetime.now(timezone.utc) - timedelta(days=7)
            for path in (self.folder / 'backups').glob('*.qbackup'):
                if path.stat().st_mtime < cutoff.timestamp():
                    path.unlink()
        # Deletion is performed via Engine so source relations and tombstones are preserved.
        cutoff_questions = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
        for question in self.engine.list_questions():
            if question['status'] in ('posted', 'external') and question['updated_at'] < cutoff_questions:
                self.engine.delete_question(question['id'], 'retention')
        with contextlib.closing(self.engine.connect()) as db, db:
            db.execute('DELETE FROM audit WHERE created_at<?', ((datetime.now(timezone.utc)-timedelta(days=180)).isoformat(),))
            db.execute('DELETE FROM sessions WHERE expires<?', (time.time(),))
            if self.store:
                db.execute('DELETE FROM login_attempts WHERE expires<?', (time.time(),))

    def tick(self, recovery=False):
        with self.engine.lock:
            try:
                self.engine.sync(recovery=recovery)
                if not recovery:
                    self.engine.auto_process()
                self.scheduler_error = ''
            except Exception:
                self.scheduler_error = '수집·자동 처리에 실패했습니다. 연결 상태와 문의 목록을 확인하세요.'
            self.process_notifications()
            self.housekeeping()


def create_app(data_dir=None, scheduler=True, *, store=None, master_key=None,
               allowed_hosts=None, setup_token=None, cron_secret=None):
    runtime = Runtime(data_dir or default_data_dir(), store=store, master_key=master_key)
    engine = runtime.engine

    @contextlib.asynccontextmanager
    async def lifespan(app):
        stop = asyncio.Event()
        async def loop():
            await asyncio.to_thread(runtime.tick, True)
            last_tick = time.monotonic()
            while not stop.is_set():
                try:
                    await asyncio.wait_for(stop.wait(), timeout=10)
                except asyncio.TimeoutError:
                    seconds = max(300, min(86400, int(engine.settings().get('poll_seconds', 14400))))
                    if time.monotonic() - last_tick >= seconds:
                        await asyncio.to_thread(runtime.tick)
                        last_tick = time.monotonic()
                    else:
                        await asyncio.to_thread(runtime.process_notifications)
        task = asyncio.create_task(loop()) if scheduler else None
        yield
        stop.set()
        if task:
            await task

    app = FastAPI(title='Q&A Assistant', lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.runtime = runtime
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts or ['127.0.0.1', 'localhost', 'testserver'])

    from workspaces import register_workspaces, PREFIX

    @app.middleware('http')
    async def guard(request, call_next):
        api_request = request.url.path.startswith(('/api/', '/v1/'))
        if request.method not in SAFE:
            origin = request.headers.get('origin')
            if origin and (urlsplit(origin).netloc != request.headers.get('host') or urlsplit(origin).scheme not in ('http','https')):
                return JSONResponse({'detail': '다른 사이트에서 보낸 변경 요청을 차단했습니다.'}, status_code=403)
            if request.headers.get('sec-fetch-site') == 'cross-site':
                return JSONResponse({'detail': '외부 사이트 요청을 허용하지 않습니다.'}, status_code=403)
            if int(request.headers.get('content-length', '0') or '0') > 200_000:
                return JSONResponse({'detail': '입력 크기가 너무 큽니다.'}, status_code=413)
        receipt_lookup = request.method == 'GET' and request.url.path == '/api/customer/inquiries'
        # Managed keys and customer sessions never touch the mutable MORU runtime.
        auth = request.headers.get('Authorization', '').partition(' ')
        managed = (request.url.path == '/v1/drafts' and auth[0].lower() == 'bearer'
                   and auth[2].startswith(PREFIX))
        independent = request.url.path.split('/')[:3] == ['', 'api', 'workspace']
        if store and api_request and not (receipt_lookup or independent or managed):
            from postgres_store import WorkspaceBusy

            try:
                async with store.request_lock():
                    await run_in_threadpool(runtime.refresh_hosted_settings)
                    response = await call_next(request)
            except WorkspaceBusy:
                response = JSONResponse({'detail': '다른 작업이 진행 중입니다. 잠시 후 다시 시도하세요.'}, status_code=503)
        else:
            response = await call_next(request)
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; form-action 'self'; base-uri 'self'"
        if request.url.path == '/developers/plans':
            response.headers['Content-Security-Policy'] = (
                "default-src 'self'; script-src 'self' https://js.tosspayments.com; "
                "style-src 'self'; img-src 'self' data:; connect-src 'self' https://*.tosspayments.com; "
                "frame-src https://*.tosspayments.com; frame-ancestors 'none'; "
                "form-action 'self' https://*.tosspayments.com; base-uri 'self'"
            )
        if api_request:
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(ValueError)
    async def invalid(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=400)

    @app.exception_handler(LookupError)
    async def missing(request, exc):
        return JSONResponse({'detail': str(exc)}, status_code=404)

    def session(request):
        token = request.cookies.get(COOKIE, '')
        if not token:
            return None
        with contextlib.closing(engine.connect()) as db, db:
            row = db.execute('SELECT users.id,users.username,users.role,sessions.csrf FROM sessions JOIN users ON users.id=sessions.user_id WHERE token_hash=? AND expires>? AND users.active=1',
                             (hashlib.sha256(token.encode()).hexdigest(), time.time())).fetchone()
        return dict(row) if row else None

    def authorized(request: Request):
        user = session(request)
        if not user:
            raise HTTPException(401, '로그인이 필요합니다.')
        if request.method not in SAFE and not secrets.compare_digest(request.headers.get('X-CSRF-Token', ''), user['csrf']):
            raise HTTPException(403, '페이지를 새로고침하고 다시 시도하세요.')
        return user

    def admin(user=Depends(authorized)):
        if user['role'] != 'admin':
            raise HTTPException(403, '관리자만 사용할 수 있습니다.')
        return user

    def me_data(request):
        with contextlib.closing(engine.connect()) as db, db:
            empty = db.execute('SELECT COUNT(*) FROM users').fetchone()[0] == 0
        user = session(request)
        result = {'setup_required': empty, 'user': {k:v for k,v in user.items() if k != 'csrf'} if user else None, 'csrf': user['csrf'] if user else None}
        if store:
            result.update(hosted=True, setup_token_required=empty)
        return result

    def create_session(user):
        token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
        with contextlib.closing(engine.connect()) as db, db:
            db.execute('INSERT INTO sessions VALUES(?,?,?,?)', (hashlib.sha256(token.encode()).hexdigest(), user['id'], csrf, time.time()+8*3600))
        result = {'setup_required': False, 'user': {k: user[k] for k in ('id','username','role')}, 'csrf': csrf}
        if store:
            result['hosted'] = True
        response = JSONResponse(result)
        response.set_cookie(COOKIE, token, max_age=8*3600, httponly=True, secure=bool(store), samesite='strict', path='/')
        return response

    def validate_account(data):
        name, password = str(data.get('username', '')).strip(), str(data.get('password', ''))
        if not 2 <= len(name) <= 40 or any(c.isspace() for c in name):
            raise ValueError('아이디는 공백 없이 2~40자로 입력하세요.')
        if not 10 <= len(password) <= 128:
            raise ValueError('비밀번호는 10~128자로 입력하세요.')
        return name, password

    @app.get('/api/me')
    def me(request: Request):
        return me_data(request)

    @app.post('/api/setup')
    def setup(data: dict):
        if store and (not setup_token or not secrets.compare_digest(str(data.get('setup_token', '')).encode(), setup_token.encode())):
            raise HTTPException(403, '초기 설정 코드를 확인하세요.')
        name, password = validate_account(data)
        with engine.lock, contextlib.closing(engine.connect()) as db, db:
            if db.execute('SELECT COUNT(*) FROM users').fetchone()[0]:
                raise HTTPException(409, '이미 초기 설정이 완료되었습니다.')
            ident = db.execute('INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?) RETURNING id', (name,hash_password(password),'admin',utcnow())).fetchone()[0]
        runtime.audit(name,'setup',ident)
        return create_session({'id':ident,'username':name,'role':'admin'})

    @app.post('/api/login')
    def login(request: Request, data: dict):
        name, password = str(data.get('username','')).strip(), str(data.get('password',''))
        address = request.client.host if request.client else 'local'
        if store:
            address = request.headers.get('x-vercel-forwarded-for', address).split(',')[0].strip()[:80]
            now = time.time()
            with contextlib.closing(engine.connect()) as db, db:
                failures = db.execute('SELECT attempts,expires FROM login_attempts WHERE address=?', (address,)).fetchone()
                if failures and failures['expires'] > now and failures['attempts'] >= 10:
                    raise HTTPException(429, '로그인 시도가 많습니다. 5분 후 다시 시도하세요.')
        attempts = [stamp for stamp in runtime.login_attempts.get(address,[]) if stamp > time.time()-300]
        if len(attempts) >= 10:
            raise HTTPException(429,'로그인 시도가 많습니다. 5분 후 다시 시도하세요.')
        with contextlib.closing(engine.connect()) as db, db:
            row = db.execute('SELECT * FROM users WHERE username=? AND active=1',(name,)).fetchone()
        if len(password)>128 or not row or not verify_password(password,row['password_hash']):
            if store:
                count = failures['attempts'] + 1 if failures and failures['expires'] > now else 1
                expires = failures['expires'] if count > 1 else now + 300
                with contextlib.closing(engine.connect()) as db, db:
                    db.execute('INSERT INTO login_attempts VALUES(?,?,?) ON CONFLICT(address) DO UPDATE SET attempts=excluded.attempts,expires=excluded.expires', (address, count, expires))
            else:
                runtime.login_attempts[address] = attempts + [time.time()]
            raise HTTPException(401,'아이디 또는 비밀번호가 올바르지 않습니다.')
        if store:
            with contextlib.closing(engine.connect()) as db, db:
                db.execute('DELETE FROM login_attempts WHERE address=?', (address,))
        else:
            runtime.login_attempts.pop(address,None)
        return create_session(dict(row))

    @app.post('/api/logout')
    def logout(request: Request,user=Depends(authorized)):
        token=request.cookies.get(COOKIE,'')
        with contextlib.closing(engine.connect()) as db, db:
            db.execute('DELETE FROM sessions WHERE token_hash=?',(hashlib.sha256(token.encode()).hexdigest(),))
        response=JSONResponse({'ok':True})
        response.delete_cookie(COOKIE)
        return response

    @app.get('/api/dashboard')
    def dashboard(user=Depends(authorized)):
        data=engine.dashboard()
        data.update(usage=runtime.usage_summary(),ai_mode='openai' if engine.ai else 'demo',started_at=runtime.started,scheduler_error=runtime.scheduler_error)
        return data

    @app.get('/api/questions')
    def questions(status:str='',search:str='',channel:str='',user=Depends(authorized)):
        return engine.list_questions(status,search[:200],channel)

    @app.get('/api/questions/{ident}')
    def question(ident:int,user=Depends(authorized)):
        return engine.question(ident)

    @app.post('/api/questions/{ident}/draft')
    def draft(ident:int,data:dict,user=Depends(authorized)):
        conclusion,reason=str(data.get('conclusion','')),str(data.get('reason',''))
        if len(conclusion)>5000 or len(reason)>5000:
            raise ValueError('결론과 이유는 각각 5,000자 이하로 입력하세요.')
        with engine.lock:
            with contextlib.closing(engine.connect()) as db:
                current = engine._question(db, ident)
            if data.get('expected_version') != current['version']:
                raise HTTPException(409,'문의 내용이 변경되었습니다. 문의를 다시 열고 내용을 확인하세요.')
            if 'expected_revision' in data and data['expected_revision'] != current['draft_revision']:
                raise HTTPException(409,'다른 작업자가 초안을 변경했습니다. 문의를 새로 열어 확인하세요.')
            if data.get('from_knowledge'):
                from moru_workflow import prepare_draft
                return prepare_draft(engine, current, user['username'])
            if data.get('generate'):
                return engine.generate_draft(ident,conclusion,reason,user['username'])
            refs = data.get('references')
            if refs is not None:
                if not isinstance(refs, list) or len(refs) > 5 or any(
                    not isinstance(ref, dict) or type(ref.get('id')) is not int or type(ref.get('version')) is not int
                    for ref in refs
                ):
                    raise ValueError('근거는 최대 5개까지 선택해 주세요.')
                refs = [(ref['id'], ref['version']) for ref in refs]
                if len({ident for ident, _ in refs}) != len(refs):
                    raise ValueError('같은 근거를 중복 선택할 수 없습니다.')
            return engine.save_draft(ident,conclusion,reason,str(data.get('draft','')),user['username'],references=refs)

    @app.post('/api/questions/{ident}/post')
    def post(ident:int,data:dict,user=Depends(authorized)):
        with engine.lock:
            with contextlib.closing(engine.connect()) as db:
                current = engine._question(db, ident)
            if data.get('expected_revision') != current['draft_revision']:
                raise HTTPException(409,'다른 작업자가 초안을 변경했습니다. 최종 답변을 다시 확인하세요.')
            return engine.post_answer(ident,user['username'],knowledge_candidate=bool(data.get('knowledge_candidate')))

    @app.post('/api/questions/{ident}/reconcile')
    def reconcile(ident:int,user=Depends(authorized)):
        return engine.reconcile(ident,user['username'])

    @app.delete('/api/questions/{ident}')
    def remove_question(ident:int,user=Depends(admin)):
        engine.delete_question(ident,user['username'])
        return {'ok':True}

    @app.get('/api/knowledge')
    def knowledge(user=Depends(authorized)):
        return engine.list_knowledge()

    @app.post('/api/knowledge')
    def save_knowledge(data:dict,user=Depends(authorized)):
        return engine.save_knowledge(data,user['username'],user['role']=='admin')

    @app.delete('/api/knowledge/{ident}')
    def remove_knowledge(ident:int,user=Depends(admin)):
        engine.delete_knowledge(ident,user['username'])
        return {'ok':True}

    @app.get('/api/search')
    def search(q:str='',user=Depends(authorized)):
        return engine.search_knowledge(q[:4000])

    @app.get('/api/settings')
    def settings(user=Depends(authorized)):
        return runtime.safe_settings()

    @app.post('/api/settings')
    def save_settings(data:dict,user=Depends(admin)):
        allowed={'mode','main_url','qna_url','poll_seconds','auto_enabled','customer_auto_enabled','allowed_categories','reply_rules','budget_krw','smtp_host','smtp_port','smtp_user','smtp_from','smtp_to','smtp_tls','smtp_app_url',
                 'model','embedding_model','use_environment_key','input_token_krw','output_token_krw','embedding_token_krw'}
        values={k:v for k,v in data.items() if k in allowed}
        for name in ('budget_krw','input_token_krw','output_token_krw','embedding_token_krw'):
            if name in values:
                value=float(values[name])
                if not 0 < value <= 1_000_000:
                    raise ValueError('비용 설정은 0보다 큰 유한한 값이어야 합니다.')
                values[name]=value
        for field in ('smtp_host','smtp_user','smtp_from','smtp_to','model','embedding_model'):
            if field in values:
                if not isinstance(values[field],str) or len(values[field])>255 or any(c in values[field] for c in '\r\n'):
                    raise ValueError('설정값 형식이 올바르지 않습니다.')
        if values.get('smtp_to'):
            recipients=[part.strip() for part in values['smtp_to'].split(',') if part.strip()]
            if not 1<=len(recipients)<=5 or any(not re.fullmatch(r'[^@\s,]+@[^@\s,]+\.[^@\s,]+',part) for part in recipients):
                raise ValueError('수신 이메일은 쉼표로 구분해 최대 5개까지 입력하세요.')
            values['smtp_to']=', '.join(recipients)
        if 'smtp_app_url' in values:
            url=str(values['smtp_app_url']).strip().rstrip('/')
            parts=urlsplit(url) if url else None
            if url and (len(url)>200 or parts.scheme not in ('http','https') or not parts.netloc or parts.path or parts.query or parts.fragment):
                raise ValueError('문의데스크 주소는 https://example.com 처럼 경로 없이 입력하세요.')
            values['smtp_app_url']=url
        if values.get('smtp_tls') is False:
            raise ValueError('이메일은 TLS 연결을 사용해야 합니다.')
        if 'smtp_port' in values and not 1<=int(values['smtp_port'])<=65535:
            raise ValueError('SMTP 포트를 확인하세요.')
        with engine.lock:
            changed_model = any(k in values and values[k]!=engine.settings().get(k) for k in ('model','embedding_model','use_environment_key')) or bool(data.get('api_key')) or bool(data.get('clear_api_key'))
            if changed_model:
                values.update(auto_enabled=False)
            engine.update_settings(values,user['username'])
            sensitive={}
            for name in ('api_key','smtp_password'):
                if data.get(name):
                    value=str(data[name])
                    if len(value)>5000:
                        raise ValueError('비밀값이 너무 깁니다.')
                    sensitive[name+'_encrypted']=encrypt_secret(value,runtime.key)
            if data.get('clear_api_key'):
                sensitive['api_key_encrypted']=''
                sensitive['use_environment_key']=False
            if changed_model:
                sensitive['evaluation_passed']=False
                quality=engine.settings().get('quality_evaluation')
                if quality:
                    sensitive['quality_evaluation']={**quality,'stale':True}
            runtime.internal_settings(sensitive)
            runtime.configure_ai()
        return runtime.safe_settings()

    @app.post('/api/connection/test')
    def connection(user=Depends(admin)):
        return engine.connection_test(user['username'])

    @app.post('/api/sync')
    def sync(user=Depends(authorized)):
        result=engine.sync(actor=user['username'])
        if engine.settings().get('auto_enabled'):
            result['automation']=engine.auto_process()
        return result

    @app.post('/api/evaluate')
    def evaluate(user=Depends(admin)):
        return engine.evaluate(user['username'])

    @app.post('/api/automation/run')
    def automate(data:dict,user=Depends(admin)):
        return engine.auto_process(user['username'],bool(data.get('dry_run',False)))

    @app.get('/api/audit')
    def audit(user=Depends(authorized)):
        return engine.audit_rows()

    @app.get('/api/notifications')
    def notifications(user=Depends(authorized)):
        with contextlib.closing(engine.connect()) as db, db:
            return [dict(r) for r in db.execute('SELECT * FROM notifications ORDER BY id DESC LIMIT 200')]

    @app.post('/api/notifications/process')
    def send_notifications(user=Depends(admin)):
        result=runtime.process_notifications()
        if not result['configured']:
            raise ValueError('운영 설정 → 이메일에서 SMTP 서버와 수신자를 먼저 설정하세요.')
        runtime.audit(user['username'],'email_process',detail=json.dumps(result))
        return result

    @app.post('/api/notifications/test')
    def test_mail(user=Depends(admin)):
        settings=engine.settings()
        try:
            client=runtime.mail_connection(settings)
            try:
                client.send_message(runtime.email_message(settings,'Q&A Assistant 알림 시험','알림 연결 시험입니다. 고객 정보는 포함하지 않습니다.',secrets.token_hex(8)))
            finally:
                client.quit()
        except Exception:
            raise ValueError('이메일 시험에 실패했습니다. SMTP 서버·TLS·계정·수신자를 확인하세요.') from None
        runtime.audit(user['username'],'email_test')
        return {'ok':True,'message':'SMTP 서버가 시험 메일을 수락했습니다.'}

    @app.get('/api/users')
    def users(user=Depends(admin)):
        with contextlib.closing(engine.connect()) as db, db:
            return [dict(r) for r in db.execute('SELECT id,username,role,active,created_at FROM users ORDER BY id')]

    @app.post('/api/users')
    def add_user(data:dict,user=Depends(admin)):
        name,password=validate_account(data)
        role=data.get('role','cs')
        if role not in ('admin','cs'):
            raise ValueError('권한은 관리자 또는 CS여야 합니다.')
        with engine.lock,contextlib.closing(engine.connect()) as db, db:
            if db.execute('SELECT COUNT(*) FROM users WHERE active=1').fetchone()[0]>=5:
                raise ValueError('첫 버전에서는 활성 계정을 최대 5개까지 지원합니다.')
            row = db.execute('INSERT INTO users(username,password_hash,role,created_at) VALUES(?,?,?,?) ON CONFLICT(username) DO NOTHING RETURNING id',
                             (name, hash_password(password), role, utcnow())).fetchone()
            if not row:
                raise ValueError('이미 사용 중인 아이디입니다.')
            ident = row[0]
        runtime.audit(user['username'],'user_create',ident)
        return {'id':ident,'username':name,'role':role,'active':True}

    @app.patch('/api/users/{ident}')
    def edit_user(ident:int,data:dict,user=Depends(admin)):
        if ident==user['id']:
            raise ValueError('현재 로그인한 계정은 비활성화할 수 없습니다.')
        active=bool(data.get('active'))
        with engine.lock,contextlib.closing(engine.connect()) as db, db:
            if active and db.execute('SELECT COUNT(*) FROM users WHERE active=1').fetchone()[0]>=5:
                raise ValueError('활성 계정은 최대 5개입니다.')
            if not db.execute('SELECT 1 FROM users WHERE id=?',(ident,)).fetchone():
                raise LookupError('계정을 찾을 수 없습니다.')
            db.execute('UPDATE users SET active=? WHERE id=?',(int(active),ident))
            db.execute('DELETE FROM sessions WHERE user_id=?',(ident,))
        runtime.audit(user['username'],'user_active',ident,str(active))
        return {'ok':True}

    @app.post('/api/backup')
    def backup(user=Depends(admin)):
        return runtime.backup(user['username'])

    @app.get('/api/backups')
    def backups(user=Depends(admin)):
        return [{'filename':p.name,'size':p.stat().st_size,'created_at':datetime.fromtimestamp(p.stat().st_mtime,timezone.utc).isoformat()}
                for p in sorted((runtime.folder/'backups').glob('*.qbackup'),reverse=True)]

    @app.post('/api/restore')
    def restore(data:dict,user=Depends(admin)):
        return runtime.restore(str(data.get('filename','')),user['username'])

    @app.get('/api/demo')
    def demo(user=Depends(authorized)):
        return engine.demo_list()

    @app.post('/api/demo')
    def demo_create(data:dict,user=Depends(authorized)):
        title,body=str(data.get('title','')).strip(),str(data.get('body','')).strip()
        if not title or not body or len(title)>200 or len(body)>12000:
            raise ValueError('제목(200자 이하)과 문의 내용(12,000자 이하)을 입력하세요.')
        return engine.demo_create(title,body,str(data.get('category','usage')))

    @app.patch('/api/demo/{ident}')
    def demo_edit(ident:int,data:dict,user=Depends(authorized)):
        return engine.demo_update(ident,{k:str(v) for k,v in data.items() if k in ('body','answer','title','category')})

    @app.post('/api/demo/fault')
    def demo_fault(data:dict,user=Depends(admin)):
        if data.get('name') not in ('offline','auth','timeout_after_post'):
            raise ValueError('지원하지 않는 장애 유형입니다.')
        return engine.demo_update(0,{'fault':data['name'],'value':bool(data.get('value'))})

    @app.post('/api/demo/prepare')
    def prepare_demo(user=Depends(admin)):
        engine.sync(actor=user['username'])
        approved = automatic = 0
        for record in engine.list_knowledge():
            if record.get('source_key', '').startswith('demo:'):
                record['status'] = 'active'
                record['auto_allowed'] = not bool(blocked_reason(record['question']+'\n'+record['answer']))
                engine.save_knowledge(record,user['username'],True)
                approved += 1
                automatic += int(record['auto_allowed'])
        return {'approved':approved,'auto_allowed':automatic,'message':'합성 FAQ를 승인했습니다. 자동 모드는 평가 통과 후 별도로 켜세요.'}

    @app.get('/health')
    def health():
        return {'status':'ok','mode':'demo'}

    if store:
        @app.get('/api/cron/collect')
        def scheduled_collect(request: Request):
            supplied = request.headers.get('authorization', '')
            if not cron_secret or not secrets.compare_digest(supplied.encode(), f'Bearer {cron_secret}'.encode()):
                raise HTTPException(401, '예약 실행 인증이 필요합니다.')
            runtime.tick()
            runtime.internal_settings({'scheduler_error': runtime.scheduler_error})
            if runtime.scheduler_error:
                raise HTTPException(502, runtime.scheduler_error)
            return {'ok': True}

    @app.get('/')
    def index():
        return FileResponse(ROOT/'static'/'index.html')

    from admin_routes import register_admin_page
    register_admin_page(app, session, ROOT/'static'/'index.html')

    from cafe24 import public_origin, register_cafe24_routes
    from customer_portal import register_customer_portal

    if store:
        origin = public_origin() or 'https://' + (
            os.environ.get('QNA_PUBLIC_HOST') or os.environ.get('VERCEL_PROJECT_PRODUCTION_URL') or 'qna-assistant.vercel.app'
        )
        register_cafe24_routes(app, runtime, admin, origin)
        runtime.public_url = origin
    register_customer_portal(app, runtime, admin)

    from quality_eval import register_quality_evaluation
    register_quality_evaluation(app, runtime, admin)

    from draft_api import register_draft_api
    register_workspaces(app, runtime, admin, ROOT)
    register_draft_api(app, runtime)

    app.mount('/static',StaticFiles(directory=ROOT/'static',check_dir=False),name='static')
    return app

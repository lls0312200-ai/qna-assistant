"""Private inquiry receipts on the existing PostgreSQL-backed board."""

import hashlib
import hmac
import json
import re
import time
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import BackgroundTasks, Depends, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from engine import MORU_CATEGORIES, SHOP_CATEGORIES, dumps, now
from moru_workflow import automatic_reference
from rag import blocked_reason, reply_rule_violation

TOKEN_PATTERN = re.compile(r'[A-Za-z0-9_-]{43}')
CATALOG = Path(__file__).parent / 'static' / 'customer-data.json'


class Inquiry(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    title: str = Field(min_length=2, max_length=120)
    body: str = Field(min_length=2, max_length=3000)
    category: str = Field(max_length=20)


def install_moru_faq(engine, actor):
    catalog = json.loads(CATALOG.read_text(encoding='utf-8'))
    patch = catalog['patch']
    prefix = f'moru-lol:{patch}:'
    valid = (datetime.now(timezone.utc) + timedelta(days=90)).isoformat()
    stamp = now()
    with engine.lock, closing(engine.connect()) as db, db:
        settings = engine._settings(db)
        if settings.get('moru_faq_patch') == patch:
            return 0
        old = db.execute("""SELECT id FROM knowledge WHERE status!='inactive' AND
            (source_key LIKE ? OR (source_key LIKE ? AND source_key NOT LIKE ?))""",
                         ('moru-template:%', 'moru-lol:%', prefix + '%')).fetchall()
        for row in old:
            db.execute("UPDATE knowledge SET status='inactive',auto_allowed=0,version=version+1,updated_at=? WHERE id=?", (stamp, row['id']))
            engine._invalidate(db, row['id'])
        settings = engine._settings(db)
        rules = settings['reply_rules']
        if rules['exception_policy'] == '주문 상태나 상품 상태를 확인해야 하면 담당자가 확인 후 안내합니다.':
            rules['exception_policy'] = '아이템 조건이나 적용 모드가 불분명하면 담당자가 패치와 게임 모드를 확인한 뒤 안내합니다.'
            settings['rules_version'] += 1
        added = 0
        for entry in catalog['faq']:
            key = prefix + entry['id']
            if db.execute("SELECT 1 FROM deleted_items WHERE kind='knowledge_source' AND external_id=?", (key,)).fetchone():
                continue
            question, answer, category = entry['question'], entry['answer'], entry['category']
            source = f"MORU {patch} · {catalog['sources'][entry['source']]}"
            allow_auto = (
                category in MORU_CATEGORIES
                and not blocked_reason(question + '\n' + answer)
                and not reply_rule_violation(question, answer, settings, automatic=True)
            )
            row = db.execute("""INSERT INTO knowledge(question,answer,category,status,auto_allowed,
                valid_until,source,source_key,approved_by,updated_at)
                VALUES(?,?,?,'active',?,?,?,?,?,?) ON CONFLICT(source_key) DO NOTHING RETURNING id""",
                (question, answer, category, int(allow_auto), valid, source, key, actor, stamp)).fetchone()
            added += row is not None
        settings.update(moru_faq_patch=patch, auto_enabled=False, customer_auto_enabled=False, evaluation_passed=False)
        if settings.get('evaluation'):
            settings['evaluation'] = {**settings['evaluation'], 'passed': False, 'stale': True}
        if settings.get('quality_evaluation'):
            settings['quality_evaluation'] = {**settings['quality_evaluation'], 'stale': True}
        engine._put_settings(db, settings)
        engine._audit(db, actor, 'knowledge.moru_patch', patch, {'added': added, 'retired': len(old)})
        return added


def notify_staff(runtime):
    try:
        runtime.process_notifications()
    except Exception:
        # Notification problems must never affect inquiry intake; the record stays pending.
        pass


def receipt_digest(request):
    token = request.headers.get('X-Inquiry-Receipt', '')
    if not TOKEN_PATTERN.fullmatch(token):
        raise HTTPException(400, '문의 확인 링크를 확인해 주세요.')
    return hashlib.sha256(token.encode()).hexdigest()


def take_hourly_slot(db, bucket, limit):
    window = int(time.time() // 3600)
    db.execute('DELETE FROM customer_rate_limits WHERE window_id<?', (window,))
    return db.execute('''
        INSERT INTO customer_rate_limits(address_hash,window_id,submissions) VALUES(?,?,1)
        ON CONFLICT(address_hash) DO UPDATE SET submissions=customer_rate_limits.submissions+1
        WHERE customer_rate_limits.submissions < ?
        RETURNING submissions
    ''', (bucket, window, limit)).fetchone() is not None


def register_customer_portal(app, runtime, admin):
    engine = runtime.engine

    @app.get('/shop', include_in_schema=False)
    @app.get('/shop/', include_in_schema=False)
    def storefront():
        return FileResponse(Path(__file__).parent / 'static' / 'customer.html')

    @app.post('/api/customer/inquiries', status_code=201)
    def submit_inquiry(inquiry: Inquiry, request: Request, background: BackgroundTasks):
        if inquiry.category not in SHOP_CATEGORIES:
            raise HTTPException(422, '문의 유형을 확인해 주세요.')
        digest = receipt_digest(request)
        address = request.client.host if request.client else 'unknown'
        if runtime.store:
            address = request.headers.get('x-vercel-forwarded-for', address)
        identifier = address.split(',')[0].strip()[:80]
        address_hash = hmac.digest(runtime.key, identifier.encode(), 'sha256').hex()
        with engine.lock, closing(engine.connect()) as db, db:
            receipt = db.execute('SELECT 1 FROM customer_receipts WHERE token_hash=?', (digest,)).fetchone()
            if receipt:
                return {'received': True}
            if not take_hourly_slot(db, address_hash, 10):
                raise HTTPException(429, '이 시간에 등록할 수 있는 문의 수를 초과했어요. 잠시 후 다시 시도해 주세요.')
            stamp = now()
            board_id = db.execute('''
                INSERT INTO demo_questions(title,body,category,created_at,updated_at)
                VALUES(?,?,?,?,?) RETURNING id
            ''', (inquiry.title, inquiry.body, inquiry.category, stamp, stamp)).fetchone()[0]
            db.execute('INSERT INTO customer_receipts VALUES(?,?)', (digest, board_id))
            question = db.execute('''
                INSERT INTO questions(external_id,title,body,category,status,version,decision_reason,created_at,updated_at)
                VALUES(?,?,?,?,'review',1,?,?,?) RETURNING id
            ''', (str(board_id), inquiry.title, inquiry.body, inquiry.category,
                  'MORU 고객센터 접수 · 담당자 검토 대기', stamp, stamp)).fetchone()[0]
            engine._audit(db, 'MORU 고객센터', 'customer.inquiry_received', question)
            settings = engine._settings(db)
            reference = None
            if settings['customer_auto_enabled']:
                reference = automatic_reference(inquiry.model_dump(), engine._active_knowledge(db), settings)
            if reference:
                answer_id = f'moru-faq-{question}'
                answer = reference['answer']
                sources = dumps(engine._snapshot([{**reference, 'score': 1,
                    'reason': '문의 본문이 자동 답변을 허용한 이 승인 FAQ의 질문과 정확히 일치합니다.'}]))
                db.execute('UPDATE demo_questions SET answer=?,answer_id=? WHERE id=?', (answer, answer_id, board_id))
                db.execute('''UPDATE questions SET status='posted',final_answer=?,external_answer_id=?,sources=?,
                    rule_version=?,rule_check='통과',decision_reason='승인 FAQ와 정확히 일치하여 자동 게시'
                    WHERE id=?''', (answer, answer_id, sources, settings['rules_version'], question))
                engine._audit(db, 'MORU 고객센터', 'customer.answer_automatic', question, {'source_id': reference['id']})
            else:
                db.execute('''INSERT INTO notifications(question_id,kind,status,created_at)
                    VALUES(?,'new_question','pending',?)''', (question, stamp))
        if not reference:
            # The staff mail goes out after the customer's response; failures stay in the log for retry.
            background.add_task(notify_staff, runtime)
        return {'received': True}

    @app.get('/api/customer/inquiries')
    def inquiry_status(request: Request):
        digest = receipt_digest(request)
        with closing(engine.connect()) as db:
            receipt = db.execute('''
                SELECT q.title, q.body, q.category, q.created_at, q.updated_at, q.status, q.final_answer
                FROM customer_receipts AS c
                JOIN questions AS q ON q.external_id=CAST(c.board_id AS TEXT)
                WHERE c.token_hash=?
            ''', (digest,)).fetchone()
        if not receipt:
            raise HTTPException(404, '접수 내역을 찾을 수 없어요. 문의 확인 링크를 확인해 주세요.')
        answered = receipt['status'] == 'posted'
        return {'title': receipt['title'], 'body': receipt['body'], 'category': receipt['category'],
                'created_at': receipt['created_at'], 'answered': answered,
                'answered_at': receipt['updated_at'] if answered else None,
                'answer': receipt['final_answer'] if answered else ''}

    @app.delete('/api/customer/inquiries')
    def delete_inquiry(request: Request):
        engine.delete_customer_inquiry(receipt_digest(request))
        return {'deleted': True}

    @app.post('/api/knowledge/moru-candidates')
    def import_patch_faq(user=Depends(admin)):
        return {'added': install_moru_faq(engine, user['username'])}

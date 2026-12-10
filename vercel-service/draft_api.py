"""Versioned, review-only draft generation for integrations and MORU receipts."""

import hashlib
import hmac
import json
import os
from contextlib import closing

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from customer_portal import CATALOG, receipt_digest, take_hourly_slot
from moru_workflow import DraftHeld, propose_draft
from rag import RAG, redact, reply_rules_ready


class DraftInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    question: str = Field(min_length=2, max_length=3000)
    category: str = Field(default='', max_length=80)


def register_draft_api(app, runtime):
    engine = runtime.engine
    catalog = json.loads(CATALOG.read_text(encoding='utf-8'))
    public_faqs = {f"moru-lol:{catalog['patch']}:{entry['id']}": entry for entry in catalog['faq']}
    # A separate, local search index prevents receipt requests from indexing internal knowledge.
    public_search = RAG(runtime.folder / 'public-faq-search', runtime.key)

    @app.post('/v1/drafts')
    def create_draft(request: Request, data: DraftInput | None = None):
        authorization = request.headers.get('Authorization')
        if authorization is not None:
            key = os.environ.get('QNA_DRAFT_API_KEY', '')
            scheme, _, token = authorization.partition(' ')
            if not key or scheme.lower() != 'bearer' or not hmac.compare_digest(token.encode(), key.encode()):
                raise HTTPException(401, '유효한 API 키가 필요합니다.', headers={'WWW-Authenticate': 'Bearer'})
            if data is None:
                raise HTTPException(422, 'question 필드를 입력해 주세요.')
            question = {'title': data.question, 'body': data.question, 'category': data.category}
            bucket = 'draft-api:' + hashlib.sha256(key.encode()).hexdigest()
            receipt = None
        elif 'X-Inquiry-Receipt' in request.headers:
            receipt = receipt_digest(request)
            if data is not None:
                raise HTTPException(422, '접수 링크는 접수된 문의의 초안만 요청할 수 있어요.')
            bucket = 'moru-draft:' + receipt
        else:
            raise HTTPException(401, '유효한 API 키가 필요합니다.', headers={'WWW-Authenticate': 'Bearer'})

        with engine.lock:
            with closing(engine.connect()) as db, db:
                settings = engine._settings(db)
                if receipt:
                    row = db.execute('''
                        SELECT q.title,q.body,q.category,q.status FROM customer_receipts AS c
                        JOIN questions AS q ON q.external_id=CAST(c.board_id AS TEXT)
                        WHERE c.token_hash=?
                    ''', (receipt,)).fetchone()
                    if not row:
                        raise HTTPException(404, '접수 내역을 찾을 수 없어요.')
                    if row['status'] in ('posted', 'external'):
                        raise HTTPException(409, '이미 등록된 담당자 답변을 확인해 주세요.')
                    question = dict(row)
                if not reply_rules_ready(settings):
                    raise HTTPException(503, '답변 규칙을 설정한 뒤 초안을 요청해 주세요.')
                if not take_hourly_slot(db, bucket, 3 if receipt else 60):
                    raise HTTPException(429, '이 시간에 요청할 수 있는 초안 수를 초과했어요.')
                records = engine._active_knowledge(db)

            search = engine.search_knowledge
            if receipt:
                visible = []
                for record in records:
                    faq = public_faqs.get(record['source_key'])
                    if faq and all(record[field] == faq[field] for field in ('question', 'answer', 'category')):
                        visible.append({**record, 'source': catalog['sources'][faq['source']]})
                records = visible

                def search(query):
                    return public_search.search(redact(query), records, limit=5)

            try:
                draft, evidence, note = propose_draft(engine, question, settings, records, search)
            except DraftHeld as error:
                note = '맞는 공개 FAQ를 확인하지 못했어요. 담당자 답변을 기다려 주세요.' if receipt else str(error)
                return {'status': 'needs_review', 'draft': None, 'evidence': [], 'review_note': note}
            except ValueError:
                raise HTTPException(503, '초안 생성을 완료하지 못했어요. 잠시 후 다시 시도해 주세요.') from None

        return {
            'status': 'draft',
            'draft': redact(draft),
            'evidence': [
                {'id': row['id'], 'question': row['question'], 'source': row['source'], 'reason': row['reason']}
                for row in evidence
            ],
            'review_note': '담당자가 검토하기 전의 참고용 초안이에요.' if receipt else note,
        }

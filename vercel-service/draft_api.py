"""Versioned, review-only draft generation for integrations and MORU receipts."""

import hashlib
import hmac
import json
import os
from contextlib import closing

from fastapi import HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field

from customer_portal import CATALOG, receipt_digest, take_hourly_slot
from moru_workflow import DraftHeld, exact_reference, propose_draft
from rag import RAG, redact, reply_rules_ready
from workspaces import PREFIX, digest


class DraftInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra='forbid')
    question: str = Field(min_length=2, max_length=3000)
    category: str = Field(default='', max_length=80)


def register_draft_api(app, runtime):
    engine = runtime.engine
    catalog = json.loads(CATALOG.read_text(encoding='utf-8'))
    public_faqs = {f'moru-lol:{catalog["patch"]}:{entry["id"]}': entry for entry in catalog['faq']}
    # A separate, local search index prevents receipt requests from indexing internal knowledge.
    public_search = RAG(runtime.folder / 'public-faq-search', runtime.key)

    @app.get('/v1/openapi.json', include_in_schema=False)
    def draft_contract():
        return {
            'openapi': '3.1.0',
            'info': {'title': '문의데스크 답변 초안 API', 'version': '1.0.0'},
            'components': {'securitySchemes': {'serverKey': {'type': 'http', 'scheme': 'bearer'}}},
            'paths': {
                '/v1/drafts': {
                    'post': {
                        'operationId': 'createDraft',
                        'security': [{'serverKey': []}],
                        'requestBody': {
                            'required': True,
                            'content': {'application/json': {'schema': DraftInput.model_json_schema()}},
                        },
                        'responses': {
                            '200': {
                                'description': '검토용 초안 또는 검토 요청',
                                'content': {
                                    'application/json': {
                                        'schema': {
                                            'type': 'object',
                                            'required': ['status', 'draft', 'evidence', 'review_note'],
                                            'properties': {
                                                'status': {'type': 'string', 'enum': ['draft', 'needs_review']},
                                                'draft': {'type': ['string', 'null']},
                                                'review_note': {'type': 'string'},
                                                'evidence': {
                                                    'type': 'array',
                                                    'items': {
                                                        'type': 'object',
                                                        'required': ['id', 'question', 'source', 'reason'],
                                                        'properties': {
                                                            k: {'type': 'integer' if k == 'id' else 'string'}
                                                            for k in ('id', 'question', 'source', 'reason')
                                                        },
                                                    },
                                                },
                                            },
                                        }
                                    }
                                },
                            },
                            **{
                                str(code): {'description': desc}
                                for code, desc in {
                                    401: '키 확인 필요',
                                    403: '허용되지 않은 출처',
                                    409: '근거 또는 이용 기간 변경',
                                    413: '본문 크기 초과',
                                    422: '입력 오류',
                                    429: '사용 한도 도달',
                                    503: 'AI 연결 오류',
                                }.items()
                            },
                        },
                    }
                }
            },
        }

    @app.post('/v1/drafts')
    def create_draft(request: Request, data: DraftInput | None = None):
        authorization = request.headers.get('Authorization')
        if authorization is not None:
            key = os.environ.get('QNA_DRAFT_API_KEY', '')
            scheme, _, token = authorization.partition(' ')
            if scheme.lower() == 'bearer' and token.startswith(PREFIX):
                if data is None:
                    raise HTTPException(422, 'question 필드를 입력해 주세요.')
                return managed_draft(runtime, digest(token), data)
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
                    row = db.execute(
                        """
                        SELECT q.title,q.body,q.category,q.status FROM customer_receipts AS c
                        JOIN questions AS q ON q.external_id=CAST(c.board_id AS TEXT)
                        WHERE c.token_hash=?
                    """,
                        (receipt,),
                    ).fetchone()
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
                draft, evidence, note = propose_draft(engine.ai, question, settings, records, search)
            except DraftHeld as error:
                note = '맞는 공개 FAQ를 확인하지 못했어요. 담당자 답변을 기다려 주세요.' if receipt else str(error)
                return {'status': 'needs_review', 'draft': None, 'evidence': [], 'review_note': note}
            except ValueError:
                raise HTTPException(503, '초안 생성을 완료하지 못했어요. 잠시 후 다시 시도해 주세요.') from None

        return draft_response(draft, evidence, note, receipt)


def draft_response(draft, evidence, note, receipt=None):
    return {
        'status': 'draft',
        'draft': redact(draft),
        'evidence': [
            {
                'id': row['id'],
                'question': redact(row['question']),
                'source': redact(row['source']),
                'reason': redact(row['reason']),
            }
            for row in evidence
        ],
        'review_note': '담당자가 검토하기 전의 참고용 초안이에요.' if receipt else note,
    }


def workspace_search(store, wid, records, ai, query):
    """Persist only this workspace's FAQ vectors. No local shared index or query cache."""
    entries, missing = [], []
    with store.transaction() as db:
        cached = {
            (r['id'], r['version']): r['vector']
            for r in db.execute(
                'SELECT id,version,vector FROM api_faqs WHERE workspace_id=? AND model=?',
                (wid, ai.embedding_model),
            )
        }
    for row in records:
        raw = cached.get((row['id'], row['version']))
        vector = json.loads(raw) if raw else None
        if RAG._valid_vector(vector):
            entries.append({'id': row['id'], 'vector': vector})
        else:
            missing.append(row)
    for i in range(0, len(missing), 16):
        batch = missing[i : i + 16]
        vectors = ai.embed([f'{row["question"]}\n{row["answer"]}' for row in batch])
        if len(vectors) != len(batch) or not all(RAG._valid_vector(v) for v in vectors):
            raise ValueError('검색 결과를 확인할 수 없습니다.')
        with store.transaction(True) as db:
            for row, vector in zip(batch, vectors):
                db.execute(
                    """UPDATE api_faqs SET vector=?,model=?
                              WHERE workspace_id=? AND id=? AND version=?""",
                    (json.dumps(vector), ai.embedding_model, wid, row['id'], row['version']),
                )
                entries.append({'id': row['id'], 'vector': vector})
    if not entries:
        return []
    vectors = ai.embed([redact(query)])
    if len(vectors) != 1:
        raise ValueError('검색 결과를 확인할 수 없습니다.')
    return RAG.rank(query, vectors[0], entries, records, ai.embedding_model)


def managed_draft(runtime, token_hash, data):
    store = runtime.workspaces
    space, month = store.begin_call(token_hash)
    ai = None
    status = 'error'
    try:
        records = store.references(space['id'], data.category)
        question = {'title': data.question, 'body': data.question, 'category': data.category}
        rules = {'rules_version': space['revision'], 'reply_rules': json.loads(space['rules'])}
        if records and space['budget_krw'] and not exact_reference(question, records):
            # The platform provides credentials and rates only. Never use desk knowledge or rules.
            with closing(runtime.engine.connect()) as db:
                config = runtime.engine._settings(db)
            ai = runtime.provider(config, store.meter(space['id'], month, token_hash, config))

        def search(query):
            return workspace_search(store, space['id'], records, ai, query)

        draft, sources, note = propose_draft(ai, question, rules, records, search)
        result = draft_response(draft, sources, note)
        status = 'draft'
        return result
    except DraftHeld:
        status = 'needs_review'
        return {
            'status': status,
            'draft': None,
            'evidence': [],
            'review_note': '승인된 FAQ로 답변을 확정할 수 없습니다. 담당자가 확인해 주세요.',
        }
    except ValueError:
        raise HTTPException(503, '초안 생성에 실패했습니다. 잠시 후 다시 시도하세요.') from None
    finally:
        # Do not deliver a result generated with a revoked key or outdated sources.
        try:
            if ai is not None:
                ai.close()
        finally:
            store.finish_call(space, month, token_hash, status)

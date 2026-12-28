"""Workspace-owned regression cases. All calls follow the normal draft budget path."""

import json

from fastapi import HTTPException
from pydantic import Field

from draft_api import DraftInput, managed_draft
from engine import dumps, now
from rag import redact
from workspaces import Form


class EvaluationCase(Form):
    question: str = Field(min_length=2, max_length=500)
    category: str = Field(default='', max_length=80)
    expected_id: int | None = Field(default=None, ge=1)
    phrase: str = Field(default='', max_length=100)


def results(db, wid):
    rows = db.execute(
        """
        SELECT c.id,c.question,c.category,c.expected_id,c.phrase,c.result,c.revision,c.checked_at,
               w.revision AS current_revision, f.question AS expected_question
        FROM api_eval_cases c JOIN api_workspaces w ON w.id=c.workspace_id
        LEFT JOIN api_faqs f ON f.workspace_id=c.workspace_id AND f.id=c.expected_id
        WHERE c.workspace_id=? ORDER BY c.id DESC""",
        (wid,),
    )
    cases = []
    for entry in rows:
        case = dict(entry)
        case['result'] = json.loads(case['result']) if case['result'] else None
        case['stale'] = bool(case['result'] and case['revision'] != case['current_revision'])
        cases.append(case)
    current = [c['result'] for c in cases if c['result'] and not c['stale']]
    passed = sum(r['passed'] for r in current)
    return {
        'cases': cases,
        'checked': len(current),
        'passed': passed,
        'pass_rate': round(100 * passed / len(current), 1) if current else None,
    }


def register_quality(app, runtime, session, lock_session):
    store = runtime.workspaces
    path = '/api/workspace/evaluations'
    with store.transaction() as db:
        db.executescript("""
            CREATE TABLE IF NOT EXISTS api_eval_cases(
                id INTEGER PRIMARY KEY AUTOINCREMENT, workspace_id INTEGER NOT NULL REFERENCES api_workspaces(id),
                question TEXT NOT NULL,category TEXT NOT NULL,expected_id INTEGER,phrase TEXT NOT NULL,
                result TEXT,revision INTEGER,checked_at TEXT,
                UNIQUE(workspace_id,question,category));
        """)

    @app.get(path)
    def listing(s=session):
        with store.transaction() as db:
            return results(db, s['workspace_id'])

    @app.post(path, status_code=201)
    def create(data: EvaluationCase, s=session):
        wid = s['workspace_id']
        with store.transaction(True) as db:
            lock_session(db, s)
            if data.expected_id is not None:
                faq = db.execute(
                    'SELECT category FROM api_faqs WHERE workspace_id=? AND id=?', (wid, data.expected_id)
                ).fetchone()
                if not faq:
                    raise HTTPException(404, '등록된 FAQ를 선택하세요.')
                if data.category and data.category != faq['category']:
                    raise HTTPException(422, '기대하는 FAQ와 분류가 다릅니다.')
            elif data.phrase:
                raise HTTPException(422, '검토로 넘기는 질문에는 필수 문구를 지정할 수 없습니다.')
            if db.execute('SELECT COUNT(*) FROM api_eval_cases WHERE workspace_id=?', (wid,)).fetchone()[0] >= 20:
                raise HTTPException(409, '평가 질문은 최대 20개입니다.')
            row = db.execute(
                """INSERT INTO api_eval_cases(workspace_id,question,category,expected_id,phrase)
                              VALUES(?,?,?,?,?) ON CONFLICT DO NOTHING RETURNING id""",
                (wid, redact(data.question), redact(data.category), data.expected_id, redact(data.phrase)),
            ).fetchone()
            if not row:
                raise HTTPException(409, '같은 분류의 질문이 이미 있습니다.')
            return {'id': row['id']}

    @app.delete(path + '/{ident}')
    def remove(ident: int, s=session):
        with store.transaction(True) as db:
            lock_session(db, s)
            if not db.execute(
                'DELETE FROM api_eval_cases WHERE workspace_id=? AND id=? RETURNING id', (s['workspace_id'], ident)
            ).fetchone():
                raise HTTPException(404, '평가 질문을 찾을 수 없습니다.')
        return {'ok': True}

    @app.post(path + '/{ident}/run')
    def evaluate(ident: int, s=session):
        wid = s['workspace_id']
        with store.transaction(True) as db:
            lock_session(db, s)
            case = db.execute(
                """SELECT c.*,w.revision AS current_revision,f.id AS valid_faq
                FROM api_eval_cases c JOIN api_workspaces w ON w.id=c.workspace_id
                LEFT JOIN api_faqs f ON f.id=c.expected_id AND f.workspace_id=c.workspace_id
                WHERE c.workspace_id=? AND c.id=?""",
                (wid, ident),
            ).fetchone()
            if not case:
                raise HTTPException(404, '평가 질문을 찾을 수 없습니다.')
            if case['expected_id'] and not case['valid_faq']:
                raise HTTPException(409, '연결된 FAQ가 삭제되었습니다. 평가 질문을 다시 등록하세요.')
            key = db.execute(
                """SELECT token_hash FROM api_keys WHERE workspace_id=?
                              AND revoked_at IS NULL ORDER BY id DESC LIMIT 1""",
                (wid,),
            ).fetchone()
            if not key:
                raise HTTPException(409, '평가에 사용할 서버 API 키를 먼저 발급하세요.')
        response = managed_draft(
            runtime, key['token_hash'], DraftInput(question=case['question'], category=case['category'])
        )
        cited = [e['id'] for e in response['evidence']]
        draft = response['draft'] or ''
        if case['expected_id'] is None:
            passed = response['status'] == 'needs_review' and not draft
            reason = '담당자 검토로 전달' if passed else '보류해야 할 질문에 답변함'
        elif case['expected_id'] not in cited:
            passed = False
            reason = '초안 보류' if not draft else '기대 근거 누락'
        else:
            passed = case['phrase'].casefold() in draft.casefold()
            reason = '기대 근거와 조건 일치' if passed else '필수 문구 누락'
        outcome = {'passed': passed, 'reason': reason, 'draft': draft[:600], 'cited': cited}
        with store.transaction(True) as db:
            lock_session(db, s)
            saved = db.execute(
                """UPDATE api_eval_cases SET result=?,revision=?,checked_at=?
                    WHERE workspace_id=? AND id=? AND EXISTS(
                      SELECT 1 FROM api_workspaces WHERE id=? AND revision=?) RETURNING id""",
                (dumps(outcome), case['current_revision'], now(), wid, ident, wid, case['current_revision']),
            ).fetchone()
            if not saved:
                raise HTTPException(409, '평가 중 자료가 변경되었습니다. 다시 실행하세요.')
        return outcome

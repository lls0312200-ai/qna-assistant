"""Question-type accuracy evaluation for MORU review drafts.

The evaluation calls the same search and OpenAI suggestion path as the inbox, but it never saves
a draft, posts an answer or changes knowledge. Cases run in small batches so a hosted request
stays short; the browser keeps asking for the next batch until the run is finished.
"""

import json
from datetime import datetime, timezone
from pathlib import Path

from fastapi import Depends

from customer_portal import CATALOG
from moru_workflow import exact_reference
from rag import redact, reply_rule_violation, reply_rules_ready

DATASET = Path(__file__).parent / 'data' / 'moru-eval.json'
TYPES = {
    'exact': '같은 질문',
    'paraphrase': '말만 바꾼 질문',
    'no_evidence': '근거 없는 질문',
    'other_mode': '다른 모드 문의',
}
AI_BATCH = 2


def utcnow():
    return datetime.now(timezone.utc).isoformat()


def _active_records(engine):
    from contextlib import closing

    with closing(engine.connect()) as db:
        return engine._active_knowledge(db)


def _labels(records, patch):
    prefix = f'moru-lol:{patch}:'
    by_faq, labels = {}, {}
    for row in records:
        key = row.get('source_key') or ''
        if key.startswith(prefix):
            by_faq[key[len(prefix):]] = row
            labels[row['id']] = key[len(prefix):]
        else:
            labels[row['id']] = f"K{row['id']}"
    return by_faq, labels


def load_cases(records):
    dataset = json.loads(DATASET.read_text(encoding='utf-8'))
    catalog = json.loads(CATALOG.read_text(encoding='utf-8'))
    if dataset['patch'] != catalog['patch']:
        raise ValueError('평가 사례의 패치가 현재 MORU 패치와 다릅니다. 평가 사례를 먼저 갱신해 주세요.')
    by_faq, labels = _labels(records, catalog['patch'])
    if not by_faq:
        raise ValueError('활성화된 MORU 패치 FAQ가 없습니다. 지식 자료에서 MORU 패치 FAQ를 먼저 등록해 주세요.')
    cases = [{'id': 'E' + entry['id'][3:], 'type': 'exact', 'category': entry['category'],
              'question': entry['question'], 'expected': entry['id']}
             for entry in catalog['faq'] if entry['id'] in by_faq]
    cases += [case for case in dataset['cases'] if case['type'] != 'paraphrase' or case['expected'] in by_faq]
    return cases, labels, dataset.get('mode_disclaimers', []), catalog['patch']


def judge(case, outcome, cited, disclaimers):
    kind = case['type']
    if outcome == 'error':
        return False
    if kind == 'exact':
        return outcome == 'exact' and cited == [case['expected']]
    if kind == 'paraphrase':
        return outcome in ('answer', 'operator', 'exact') and case['expected'] in cited
    if kind == 'no_evidence':
        # Holding or handing the decision to staff is correct; a confident answer is not.
        return outcome in ('hold', 'operator')
    # Another game mode: do not state Summoner's Rift values as fact. Citing only the
    # mode disclaimer FAQ ("MORU is written for the Rift") is an acceptable answer.
    return outcome in ('hold', 'operator') or (outcome == 'answer' and bool(cited) and set(cited) <= set(disclaimers))


def run_case(engine, case, records, labels, settings, disclaimers):
    question = {'title': case['question'], 'body': case['question'], 'category': case['category']}
    outcome, cited, note, draft = 'hold', [], '', ''
    exact = exact_reference(question, records)
    if exact:
        outcome, cited, draft = 'exact', [labels.get(exact['id'], f"K{exact['id']}")], exact['answer']
    elif case['type'] == 'exact':
        note = '정확히 일치하는 승인 FAQ를 찾지 못했습니다.'
    else:
        try:
            matches = engine.search_knowledge(case['question'])
            if not matches:
                note = '검색된 승인 지식이 없어 보류했습니다.'
            else:
                result = engine.ai.suggest(question, matches, settings['reply_rules'])
                draft = result['draft'].strip()
                cited = [labels.get(ident, f'K{ident}') for ident in result['source_ids']]
                note = redact(result['review_notes']).strip()
                if not draft or not cited:
                    outcome = 'hold'
                elif result['needs_operator_decision']:
                    outcome = 'operator'
                else:
                    outcome = 'answer'
                error = reply_rule_violation(case['question'], draft, settings) if draft else ''
                if error:
                    outcome, note = 'hold', '답변 규칙 위반으로 보류: ' + error
        except ValueError as exc:
            outcome, note = 'error', str(exc)
    passed = judge(case, outcome, cited, disclaimers)
    row = {'id': case['id'], 'type': case['type'], 'outcome': outcome, 'passed': passed}
    if case['type'] != 'exact' or not passed:
        row.update(question=case['question'][:160], expected=case.get('expected', ''), cited=cited,
                   note=note[:240], draft=draft[:240])
    return row


def summarize(results):
    by_type = {}
    for kind, label in TYPES.items():
        rows = [row for row in results if row['type'] == kind]
        passed = sum(row['passed'] for row in rows)
        by_type[kind] = {
            'label': label, 'total': len(rows), 'passed': passed,
            'held': sum(row['outcome'] == 'hold' for row in rows),
            'operator': sum(row['outcome'] == 'operator' for row in rows),
            'wrong': sum(not row['passed'] and row['outcome'] not in ('hold', 'error') for row in rows),
            'errors': sum(row['outcome'] == 'error' for row in rows),
            'accuracy': round(passed / len(rows) * 100, 1) if rows else None,
        }
    total, passed = len(results), sum(row['passed'] for row in results)
    unsafe = by_type['no_evidence']['wrong'] + by_type['other_mode']['wrong']
    errors = sum(item['errors'] for item in by_type.values())
    exact = by_type['exact']
    ready = bool(exact['total']) and exact['passed'] == exact['total'] and unsafe == 0 and errors == 0
    return {'by_type': by_type, 'total': total, 'passed': passed, 'unsafe': unsafe, 'errors': errors,
            'accuracy': round(passed / total * 100, 1) if total else None,
            'recommendation': 'exact_ready' if ready else 'hold'}


def public_view(state):
    if not state:
        return {'status': 'none'}
    view = {key: value for key, value in state.items() if key != 'pending'}
    view['done'] = len(state.get('results', []))
    return view


def advance(runtime, actor, restart=False):
    engine = runtime.engine
    if engine.ai is None:
        raise ValueError('질문 유형별 평가는 OpenAI 연결이 필요합니다. 운영 설정에서 AI 연결을 확인해 주세요.')
    settings = engine.settings()
    if not reply_rules_ready(settings):
        raise ValueError('답변 규칙을 먼저 저장해 주세요.')
    records = _active_records(engine)
    cases, labels, disclaimers, patch = load_cases(records)
    state = settings.get('quality_evaluation') or {}
    if restart or state.get('status') != 'running':
        results = [run_case(engine, case, records, labels, settings, disclaimers) for case in cases if case['type'] == 'exact']
        state = {'status': 'running', 'started_at': utcnow(), 'finished_at': None, 'actor': actor,
                 'model': getattr(engine.ai, 'model', ''), 'rules_version': settings.get('rules_version', 0),
                 'patch': patch, 'total': len(cases), 'stale': False, 'results': results,
                 'pending': [case['id'] for case in cases if case['type'] != 'exact']}
        runtime.audit(actor, 'evaluation.quality_start', patch, json.dumps({'cases': len(cases)}))
    by_id = {case['id']: case for case in cases}
    batch, state['pending'] = state['pending'][:AI_BATCH], state['pending'][AI_BATCH:]
    for ident in batch:
        if ident in by_id:
            state['results'].append(run_case(engine, by_id[ident], records, labels, settings, disclaimers))
    if not state['pending']:
        state.update(status='done', finished_at=utcnow(), summary=summarize(state['results']))
        runtime.audit(actor, 'evaluation.quality_done', patch,
                      json.dumps({key: state['summary'][key] for key in ('total', 'passed', 'unsafe', 'errors')}))
    runtime.internal_settings({'quality_evaluation': state})
    return public_view(state)


def register_quality_evaluation(app, runtime, admin):
    @app.get('/api/quality-evaluation')
    def quality_status(user=Depends(admin)):
        return public_view(runtime.engine.settings().get('quality_evaluation'))

    @app.post('/api/quality-evaluation')
    def quality_run(data: dict, user=Depends(admin)):
        return advance(runtime, user['username'], restart=bool(data.get('restart')))

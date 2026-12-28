"""Grounded review drafts and exact-match replies for the MORU inbox."""

import unicodedata
from contextlib import closing

from engine import Engine, SHOP_AUTO_CATEGORIES
from rag import blocked_reason, redact, reply_rule_violation


def matching_text(value):
    text = unicodedata.normalize("NFC", value).casefold()
    return " ".join(text.split()).rstrip("?.!？。！").rstrip()


def exact_reference(question, records):
    body = matching_text(question["body"])
    title = matching_text(question["title"])
    category_title = matching_text(question["category"] + " 문의")
    if not body or title not in (body, "문의", category_title, "상품 문의", "배송 문의", "사이즈 문의"):
        return None
    records = [row for row in records if matching_text(row["question"]) == body]
    if len({row["answer"].strip() for row in records}) != 1:
        return None
    same_category = [row for row in records if not question["category"] or row["category"] == question["category"]]
    return max(same_category, key=lambda row: row["auto_allowed"], default=None)


def automatic_reference(question, records, settings):
    if not settings["customer_auto_enabled"] or question["category"] not in SHOP_AUTO_CATEGORIES:
        return None
    if blocked_reason(question["title"]) or blocked_reason(question["body"]):
        return None
    reference = exact_reference(question, records)
    if not reference or not reference["auto_allowed"] or blocked_reason(reference["answer"]):
        return None
    if reply_rule_violation(question["body"], reference["answer"], settings, automatic=True):
        return None
    return reference


def hold(engine, question, actor, message):
    """Keep the AI's explanation on the inquiry when it found no evidence; the draft itself is untouched."""
    with closing(engine.connect()) as db, db:
        db.execute("UPDATE questions SET decision_reason=? WHERE id=? AND draft_revision=?",
                   (message, question["id"], question["draft_revision"]))
        engine._audit(db, actor, "draft.evidence_not_found", question["id"])


class DraftHeld(ValueError):
    def __init__(self, message, *, record_decision=False):
        super().__init__(message)
        self.record_decision = record_decision


def propose_draft(ai, question, settings, records, search, *, staff=False):
    """Build a grounded draft without modifying any inquiry."""
    exact = exact_reference(question, records)
    if exact:
        draft = exact["answer"]
        sources = Engine._snapshot([{**exact, "score": 1,
                                     "reason": "문의 본문이 이 승인 FAQ의 질문과 정확히 일치해 FAQ 답변을 그대로 사용했습니다."}])
        note = "정확히 일치하는 승인 FAQ를 적용했습니다."
    elif ai:
        matches = search(Engine._query(question))
        if not matches:
            raise DraftHeld("승인된 참고 지식을 찾지 못했습니다. 담당자가 직접 검토해 주세요.")
        result = ai.suggest(question, matches, settings["reply_rules"])
        draft = result["draft"].strip()
        # The AI picks the evidence and says why; keep its order and reasons.
        reasons = result.get("source_reasons") or {}
        rows = {row["id"]: row for row in matches}
        sources = Engine._snapshot([{**rows[ident], "reason": reasons.get(ident, "")}
                                    for ident in result["source_ids"] if ident in rows])
        note = redact(result["review_notes"]).strip()
        if not draft or not sources:
            message = "AI가 승인 지식에서 이 문의에 맞는 근거를 찾지 못해 초안을 보류했습니다. " + (note or "담당자가 직접 검토해 주세요.")
            raise DraftHeld(message, record_decision=True)
        if result["needs_operator_decision"]:
            if not staff:
                raise DraftHeld("담당자가 조건을 확인해야 합니다.")
            note = "조건을 확인한 뒤 담당자가 판단해야 합니다. " + note
    else:
        raise DraftHeld("정확히 일치하는 승인 FAQ가 없습니다. 참고 지식을 검토해 작성하거나 관리자 설정에서 AI 연결을 완료해 주세요.")
    error = reply_rule_violation(Engine._query(question), draft, settings)
    if error:
        raise DraftHeld("생성된 초안을 보류했습니다. " + error)
    return draft, sources, note or "근거에 따라 작성한 초안 · 담당자 검토 대기"


def prepare_draft(engine, question, actor):
    if question["status"] not in ("review", "draft"):
        raise ValueError("처리가 끝났거나 게시 확인이 필요한 문의입니다.")
    settings = engine.settings()
    with closing(engine.connect()) as db:
        records = engine._active_knowledge(db)
    try:
        draft, sources, note = propose_draft(engine.ai, question, settings, records, engine.search_knowledge, staff=True)
    except DraftHeld as error:
        if error.record_decision:
            hold(engine, question, actor, str(error))
        raise
    return engine.save_draft(question["id"], question["conclusion"], question["reason"], draft, actor,
                             sources=sources, decision=note)

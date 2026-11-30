"""Grounded review drafts and exact-match replies for the MORU inbox."""

import unicodedata
from contextlib import closing

from engine import SHOP_AUTO_CATEGORIES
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
    same_category = [row for row in records if row["category"] == question["category"]]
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


def prepare_draft(engine, question, actor):
    if question["status"] not in ("review", "draft"):
        raise ValueError("처리가 끝났거나 게시 확인이 필요한 문의입니다.")
    settings = engine.settings()
    with closing(engine.connect()) as db:
        exact = exact_reference(question, engine._active_knowledge(db))
    if exact:
        draft = exact["answer"]
        sources = engine._snapshot([{**exact, "score": 1}])
        note = "정확히 일치하는 승인 FAQ를 적용했습니다."
    elif engine.ai:
        matches = engine.search_knowledge(engine._query(question))
        if not matches:
            raise ValueError("승인된 참고 지식을 찾지 못했습니다. 담당자가 직접 검토해 주세요.")
        result = engine.ai.suggest(question, matches, settings["reply_rules"])
        draft = result["draft"].strip()
        sources = engine._snapshot([row for row in matches if row["id"] in result["source_ids"]])
        note = redact(result["review_notes"]).strip()
        if not draft or not sources:
            raise ValueError(note or "적용할 근거를 확인하지 못했습니다. 담당자가 직접 검토해 주세요.")
        if result["needs_operator_decision"]:
            note = "조건을 확인한 뒤 담당자가 판단해야 합니다. " + note
    else:
        raise ValueError("정확히 일치하는 승인 FAQ가 없습니다. 참고 지식을 검토해 작성하거나 관리자 설정에서 AI 연결을 완료해 주세요.")
    error = reply_rule_violation(engine._query(question), draft, settings)
    if error:
        raise ValueError("생성된 초안을 보류했습니다. " + error)
    return engine.save_draft(question["id"], question["conclusion"], question["reason"], draft, actor,
                             sources=sources, decision=note or "근거에 따라 작성한 초안 · 담당자 검토 대기")

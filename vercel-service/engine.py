"""Persistent, single-process workflow for the explicitly simulated Q&A board."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from demo_data import EVALUATION, FAQS, PAST_UNANSWERED
from rag import RAG, blocked_reason, redact, reply_rule_violation, reply_rules_ready, should_auto
from security import load_master_key

MORU_CATEGORIES = ('아이템', '장화', '구매·판매', '포지션 퀘스트')
SHOP_AUTO_CATEGORIES = (*MORU_CATEGORIES, '배송', '상품', '사이즈')
SHOP_CATEGORIES = (*SHOP_AUTO_CATEGORIES, '교환반품', '환불', '결제', '기타')


def now():
    return datetime.now(timezone.utc).isoformat()


def dumps(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


DEFAULTS = {
    "mode": "demo", "main_url": "demo://board", "qna_url": "demo://board/qna",
    "poll_seconds": 14400, "auto_enabled": False, "customer_auto_enabled": False,
    "allowed_categories": ["usage", "hours", "policy"], "last_sync": None,
    "reply_rules": {"tone": "", "forbidden_phrases": [], "required_phrases": [],
                    "blocked_topics": [], "exception_policy": ""}, "rules_version": 0,
    "connection_status": "미연결 · 모의 게시판", "evaluation_passed": False,
    "budget_krw": 30000, "smtp_host": "", "smtp_port": 587,
    "smtp_user": "", "smtp_from": "", "smtp_to": "", "smtp_tls": True,
    "baseline_complete": False, "demo_seeded": False, "evaluation": None,
    "demo_faults": {"offline": False, "auth": False, "timeout_after_post": False},
}


class Engine:
    def __init__(self, data_dir: Path, ai=None, store=None, key=None):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = self.data_dir / "qna.sqlite3"
        self.store = store
        self.key = key if key is not None else load_master_key(self.data_dir)
        # ponytail: one local process; use a worker queue if deployment grows.
        self.lock = threading.RLock()
        self.ai = ai
        self.rag = RAG(self.data_dir, self.key, ai=ai, vector_connect=store.connect if store else None)
        with self.lock, closing(self.connect()) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY CHECK(id=1), data TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,actor TEXT,action TEXT,target TEXT,detail TEXT,created_at TEXT);
                CREATE TABLE IF NOT EXISTS demo_questions(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,title TEXT NOT NULL,body TEXT NOT NULL,category TEXT NOT NULL,
                    version INTEGER NOT NULL DEFAULT 1,answer TEXT NOT NULL DEFAULT '',answer_id TEXT,
                    answer_key TEXT,created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS customer_receipts(
                    token_hash TEXT PRIMARY KEY,
                    board_id INTEGER UNIQUE NOT NULL REFERENCES demo_questions(id) ON DELETE CASCADE);
                CREATE TABLE IF NOT EXISTS customer_rate_limits(
                    address_hash TEXT PRIMARY KEY, window_id INTEGER NOT NULL, submissions INTEGER NOT NULL);
                CREATE TABLE IF NOT EXISTS questions(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,external_id TEXT UNIQUE NOT NULL,title TEXT NOT NULL,body TEXT NOT NULL,
                    category TEXT NOT NULL,status TEXT NOT NULL,baseline INTEGER NOT NULL DEFAULT 0,
                    recovery INTEGER NOT NULL DEFAULT 0,version INTEGER NOT NULL,conclusion TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '',draft TEXT NOT NULL DEFAULT '',draft_version INTEGER,draft_revision INTEGER NOT NULL DEFAULT 0,
                    final_answer TEXT NOT NULL DEFAULT '',decision_reason TEXT NOT NULL DEFAULT '',
                    external_answer_id TEXT,sources TEXT NOT NULL DEFAULT '[]',rule_version INTEGER,
                    rule_check TEXT NOT NULL DEFAULT '',human_confirmed INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT,updated_at TEXT);
                CREATE TABLE IF NOT EXISTS knowledge(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,question TEXT NOT NULL,answer TEXT NOT NULL,category TEXT NOT NULL,
                    status TEXT NOT NULL,version INTEGER NOT NULL DEFAULT 1,auto_allowed INTEGER NOT NULL DEFAULT 0,
                    valid_until TEXT NOT NULL,source TEXT NOT NULL DEFAULT '',source_key TEXT UNIQUE,
                    approved_by TEXT,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS notifications(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,question_id INTEGER,kind TEXT NOT NULL,status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,next_attempt TEXT,last_error TEXT,created_at TEXT,
                    UNIQUE(question_id,kind));
                CREATE TABLE IF NOT EXISTS outbox(
                    id INTEGER PRIMARY KEY AUTOINCREMENT,question_id INTEGER UNIQUE NOT NULL,operation_key TEXT UNIQUE NOT NULL,
                    expected_version INTEGER NOT NULL,answer TEXT NOT NULL,sources TEXT NOT NULL,
                    auto INTEGER NOT NULL DEFAULT 0,knowledge_candidate INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,external_answer_id TEXT,attempts INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS deleted_items(
                    kind TEXT NOT NULL,external_id TEXT NOT NULL,deleted_at TEXT NOT NULL,
                    PRIMARY KEY(kind,external_id));
            """)
            if not self.store:
                question_columns = {r[1] for r in db.execute('PRAGMA table_info(questions)')}
                if 'draft_revision' not in question_columns:
                    db.execute('ALTER TABLE questions ADD COLUMN draft_revision INTEGER NOT NULL DEFAULT 0')
                if 'rule_version' not in question_columns:
                    db.execute('ALTER TABLE questions ADD COLUMN rule_version INTEGER')
                if 'rule_check' not in question_columns:
                    db.execute("ALTER TABLE questions ADD COLUMN rule_check TEXT NOT NULL DEFAULT ''")
                if 'human_confirmed' not in question_columns:
                    db.execute('ALTER TABLE questions ADD COLUMN human_confirmed INTEGER NOT NULL DEFAULT 0')
            db.execute("INSERT INTO settings VALUES(1,?) ON CONFLICT(id) DO NOTHING", (dumps(DEFAULTS),))
            settings = self._settings(db)
            if not settings.get("demo_seeded"):
                timestamp = now()
                for title, category, answer in FAQS:
                    db.execute("INSERT INTO demo_questions(title,body,category,answer,answer_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?)",
                               (title, title, category, answer, "seed-" + uuid.uuid4().hex, timestamp, timestamp))
                for title, body, category in PAST_UNANSWERED:
                    db.execute("INSERT INTO demo_questions(title,body,category,created_at,updated_at) VALUES(?,?,?,?,?)",
                               (title, body, category, timestamp, timestamp))
                settings["demo_seeded"] = True
                self._put_settings(db, settings)

    def connect(self):
        if self.store:
            return self.store.connect()
        db = sqlite3.connect(self.db_path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA journal_mode=WAL")
        return db

    def _settings(self, db):
        return {**DEFAULTS, **json.loads(db.execute("SELECT data FROM settings WHERE id=1").fetchone()[0])}

    def _put_settings(self, db, settings):
        db.execute("UPDATE settings SET data=? WHERE id=1", (dumps(settings),))

    def settings(self):
        with self.lock, closing(self.connect()) as db:
            return self._settings(db)

    def _audit(self, db, actor, action, target="", detail=None):
        db.execute("INSERT INTO audit(actor,action,target,detail,created_at) VALUES(?,?,?,?,?)",
                   (str(actor), action, str(target), dumps(detail or {}), now()))

    def update_settings(self, data, actor):
        with self.lock, closing(self.connect()) as db, db:
            settings = self._settings(db)
            if data.get("mode", "demo") != "demo":
                raise ValueError("실제 사이트 연동은 아직 제공하지 않습니다. 모의 게시판을 사용해 주세요.")
            if "poll_seconds" in data and not 300 <= int(data["poll_seconds"]) <= 86400:
                raise ValueError("수집 주기는 300~86,400초여야 합니다.")
            if "allowed_categories" in data:
                if not isinstance(data["allowed_categories"], list) or not set(data["allowed_categories"]).issubset({"usage", "hours", "policy"}):
                    raise ValueError("허용 범주가 올바르지 않습니다.")
            if "customer_auto_enabled" in data and type(data["customer_auto_enabled"]) is not bool:
                raise ValueError("고객센터 자동 답변 설정값을 확인해 주세요.")
            rules_changed = False
            if "reply_rules" in data:
                rules = data["reply_rules"]
                if not isinstance(rules, dict):
                    raise ValueError("답변 규칙 형식이 올바르지 않습니다.")
                allowed_rule_fields = {"tone", "forbidden_phrases", "required_phrases", "blocked_topics", "exception_policy"}
                if set(rules) - allowed_rule_fields:
                    raise ValueError("지원하지 않는 답변 규칙 항목이 있습니다.")
                normalized = {}
                for name in ("tone", "exception_policy"):
                    value = str(rules.get(name, "")).strip()
                    if not value or len(value) > 500:
                        raise ValueError("말투와 예외 처리 기준은 1~500자로 입력하세요.")
                    normalized[name] = value
                for name in ("forbidden_phrases", "required_phrases", "blocked_topics"):
                    values = rules.get(name, [])
                    if not isinstance(values, list) or len(values) > 50:
                        raise ValueError("규칙 목록은 항목별 최대 50개까지 입력할 수 있습니다.")
                    cleaned = []
                    for value in values:
                        value = str(value).strip()
                        if not value or len(value) > 100:
                            raise ValueError("규칙 문구는 1~100자로 입력하세요.")
                        if value not in cleaned:
                            cleaned.append(value)
                    normalized[name] = cleaned
                rules_changed = normalized != settings.get("reply_rules")
                data["reply_rules"] = normalized
                if rules_changed:
                    data["rules_version"] = int(settings.get("rules_version", 0)) + 1
                    data["evaluation_passed"] = False
                    data["auto_enabled"] = False
                    data["customer_auto_enabled"] = False
                    if settings.get("quality_evaluation"):
                        data["quality_evaluation"] = {**settings["quality_evaluation"], "stale": True}
            prospective = {**settings, **data}
            if data.get("customer_auto_enabled"):
                if not reply_rules_ready(prospective):
                    raise ValueError("답변 규칙을 먼저 저장해 주세요.")
                if not any(row["auto_allowed"] and row["category"] in SHOP_AUTO_CATEGORIES for row in self._active_knowledge(db)):
                    raise ValueError("자동 사용을 허용한 유효한 FAQ가 필요합니다.")
            if data.get("auto_enabled"):
                if not reply_rules_ready(prospective):
                    raise ValueError("답변 규칙을 저장한 후 자동 모드를 켤 수 있습니다.")
                if not prospective.get("evaluation_passed"):
                    raise ValueError("모의 품질 평가를 통과한 후 자동 모드를 켤 수 있습니다.")
                if not self._active_knowledge(db):
                    raise ValueError("승인된 활성 지식이 필요합니다.")
            settings.update(data)
            settings["mode"] = "demo"
            self._put_settings(db, settings)
            if rules_changed:
                db.execute("UPDATE questions SET status='review',draft_version=NULL,draft_revision=draft_revision+1,decision_reason=?,updated_at=? WHERE status='draft'",
                           ("답변 규칙이 변경되어 초안을 다시 검토해야 합니다.", now()))
            self._audit(db, actor, "settings.update", detail={"fields": sorted(data.keys())})
            return settings

    def _row(self, row):
        if row is None:
            raise LookupError("항목을 찾을 수 없습니다.")
        item = dict(row)
        for key in ("baseline", "recovery", "auto_allowed", "human_confirmed", "customer_received"):
            if key in item:
                item[key] = bool(item[key])
        if "sources" in item:
            item["sources"] = json.loads(item["sources"])
        return item

    def _question(self, db, question_id):
        return self._row(db.execute("""
            SELECT q.*, EXISTS(SELECT 1 FROM customer_receipts AS c
                WHERE CAST(c.board_id AS TEXT)=q.external_id) AS customer_received
            FROM questions AS q WHERE q.id=?
        """, (question_id,)).fetchone())

    def list_questions(self, status="", search="", channel=""):
        clauses, values = [], []
        if channel == "customer":
            clauses.append("EXISTS (SELECT 1 FROM customer_receipts AS c WHERE CAST(c.board_id AS TEXT)=questions.external_id)")
        elif channel == "test":
            clauses.append("NOT EXISTS (SELECT 1 FROM customer_receipts AS c WHERE CAST(c.board_id AS TEXT)=questions.external_id)")
        if status == "baseline":
            clauses.append("baseline=1 AND status IN ('review','draft')")
        elif status == "customer":
            clauses.append("EXISTS (SELECT 1 FROM customer_receipts AS c WHERE CAST(c.board_id AS TEXT)=questions.external_id)")
        elif status:
            clauses.append("status=?")
            values.append(status)
        if search:
            substring_position = 'strpos' if self.store else 'instr'
            clauses.append(f"({substring_position}(title,?)>0 OR {substring_position}(body,?)>0)")
            values += [search, search]
        sql = "SELECT * FROM questions" + (" WHERE " + " AND ".join(clauses) if clauses else "") + " ORDER BY id DESC"
        with self.lock, closing(self.connect()) as db:
            return [self._row(row) for row in db.execute(sql, values)]

    def question(self, question_id):
        with self.lock, closing(self.connect()) as db:
            item = self._question(db, question_id)
            if item["status"] in ("posted", "external"):
                return item
            current = {row["id"]: row["version"] for row in self._active_knowledge(db)}
        for source in item["sources"]:
            source["current"] = current.get(source["id"]) == source["version"]
        try:
            item["matches"] = self.search_knowledge(self._query(item))
            item["search_error"] = None
        except Exception:
            item["matches"] = []
            item["search_error"] = "검색을 완료하지 못했습니다. 수동 편집은 계속할 수 있습니다."
        return item

    @staticmethod
    def _query(question):
        title, body = question.get("title", "").strip(), question.get("body", "").strip()
        return title if not body or body == title else title + "\n" + body

    def dashboard(self):
        with self.lock, closing(self.connect()) as db:
            counts = {"review": 0, "draft": 0, "posted": 0, "confirm": 0}
            customer_questions = "FROM questions AS q JOIN customer_receipts AS c ON CAST(c.board_id AS TEXT)=q.external_id"
            counts.update({row[0]: row[1] for row in db.execute("SELECT q.status,COUNT(*) " + customer_questions + " GROUP BY q.status")})
            metrics = self._customer_metrics(db, customer_questions)
            settings = self._settings(db)
            evaluation = settings.get("quality_evaluation") or {}
            summary = evaluation.get("summary") or {}
            quality = {"status": evaluation.get("status"), "finished_at": evaluation.get("finished_at"),
                       "stale": evaluation.get("stale"), "accuracy": summary.get("accuracy"),
                       "recommendation": summary.get("recommendation")}
            return {"counts": counts, "connection_status": settings["connection_status"],
                    "last_sync": settings["last_sync"], "auto_enabled": settings["auto_enabled"],
                    "customer_auto_enabled": settings["customer_auto_enabled"],
                    "rules_version": settings.get("rules_version", 0),
                    "knowledge_active": len(self._active_knowledge(db)),
                    "notifications": [dict(row) for row in db.execute("SELECT * FROM notifications ORDER BY id DESC LIMIT 10")],
                    "questions": [self._row(row) for row in db.execute(
                        "SELECT q.id,q.title,q.status,q.category,q.created_at " + customer_questions + " ORDER BY q.id DESC LIMIT 8")],
                    "evaluation": settings.get("evaluation"), "mode": "demo", "metrics": metrics,
                    "quality": quality,
                    "customer_count": db.execute("SELECT COUNT(*) FROM customer_receipts").fetchone()[0]}

    @staticmethod
    def _customer_metrics(db, customer_questions):
        """Operational outcomes for customer inquiries. Times are measured to the last update of a posted answer."""
        rows = db.execute("SELECT q.status,q.created_at,q.updated_at,q.sources,q.human_confirmed " + customer_questions).fetchall()
        posted = [row for row in rows if row["status"] == "posted"]
        minutes = []
        for row in posted:
            try:
                start = datetime.fromisoformat(str(row["created_at"]))
                end = datetime.fromisoformat(str(row["updated_at"] or row["created_at"]))
                minutes.append(max(0.0, (end - start).total_seconds() / 60))
            except (TypeError, ValueError):
                continue
        grounded = sum(1 for row in posted if json.loads(row["sources"] or "[]"))
        reused = db.execute("SELECT COUNT(*) FROM knowledge WHERE source_key LIKE ?", ("reply:%",)).fetchone()[0]
        return {"total": len(rows), "answered": len(posted),
                "automatic": sum(1 for row in posted if not row["human_confirmed"]),
                "grounded": grounded, "knowledge_from_replies": reused,
                "average_minutes": round(sum(minutes) / len(minutes), 1) if minutes else None}

    def _check_connection(self, settings):
        if settings.get("mode") != "demo":
            raise ValueError("실제 사이트용 연결 모듈이 없습니다.")
        faults = settings.get("demo_faults", {})
        if faults.get("offline"):
            raise ValueError("모의 게시판 연결 끊김 상태입니다.")
        if faults.get("auth") or faults.get("fail_auth"):
            raise ValueError("모의 게시판 인증 실패 상태입니다.")

    def connection_test(self, actor):
        with self.lock, closing(self.connect()) as db, db:
            settings = self._settings(db)
            try:
                self._check_connection(settings)
                settings["connection_status"] = "정상 · 모의 게시판"
                ok = True
            except ValueError as exc:
                settings["connection_status"] = str(exc)
                ok = False
            self._put_settings(db, settings)
            self._audit(db, actor, "connection.test", detail={"ok": ok, "mode": "demo"})
            return {"ok": ok, "status": settings["connection_status"], "mode": "demo"}

    def _candidate(self, db, question, answer, source_key):
        if db.execute("SELECT 1 FROM deleted_items WHERE kind='knowledge_source' AND external_id=?", (source_key,)).fetchone():
            return
        if db.execute("SELECT 1 FROM knowledge WHERE source_key=?", (source_key,)).fetchone():
            return
        db.execute("INSERT INTO knowledge(question,answer,category,status,valid_until,source,source_key,updated_at) VALUES(?,?,?,'candidate',?,?,?,?)",
                   (redact(self._query(question)), redact(answer), question["category"],
                    (datetime.now(timezone.utc) + timedelta(days=90)).isoformat(),
                    "demo://board/qna/" + str(question["external_id"]), source_key, now()))

    def sync(self, actor="system", recovery=False):
        with self.lock, closing(self.connect()) as db:
            settings = self._settings(db)
            try:
                self._check_connection(settings)
            except ValueError as exc:
                with db:
                    settings["connection_status"] = str(exc)
                    self._put_settings(db, settings)
                    self._audit(db, actor, "sync.failed", detail={"mode": "demo"})
                raise
            initial = not settings.get("baseline_complete")
            added = changed = 0
            with db:
                for board in db.execute("SELECT * FROM demo_questions ORDER BY id").fetchall():
                    external_id = str(board["id"])
                    if db.execute("SELECT 1 FROM deleted_items WHERE kind='question' AND external_id=?", (external_id,)).fetchone():
                        continue
                    existing = db.execute("SELECT * FROM questions WHERE external_id=?", (external_id,)).fetchone()
                    if existing is None:
                        status = "external" if board["answer"] else "review"
                        reason = "최초 수집한 과거 문의 · 수동 검토 대상" if initial else ("중단 후 복구 문의 · 수동 검토 대상" if recovery else "새 문의 · 검토 대기")
                        question_id = db.execute("INSERT INTO questions(external_id,title,body,category,status,baseline,recovery,version,final_answer,decision_reason,external_answer_id,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) RETURNING id",
                                            (external_id, board["title"], board["body"], board["category"], status,
                                             int(initial), int(recovery and not initial), board["version"], board["answer"],
                                             reason, board["answer_id"], board["created_at"], now())).fetchone()[0]
                        added += 1
                        if not initial and not board["answer"]:
                            db.execute("INSERT INTO notifications(question_id,kind,status,created_at) VALUES(?,'new_question','pending',?) ON CONFLICT(question_id,kind) DO NOTHING", (question_id, now()))
                        if board["answer"]:
                            self._candidate(db, self._question(db, question_id), board["answer"], "demo:" + external_id)
                    else:
                        question_id = existing["id"]
                        if board["version"] != existing["version"]:
                            db.execute("UPDATE questions SET title=?,body=?,category=?,version=?,draft='',draft_version=NULL,sources='[]',status=?,decision_reason=?,updated_at=? WHERE id=?",
                                       (board["title"], board["body"], board["category"], board["version"],
                                        "external" if board["answer"] else "review", "문의가 수정되어 다시 검토해야 합니다.", now(), question_id))
                            changed += 1
                        if board["answer"] and existing["status"] not in ("posted", "external"):
                            job = db.execute("SELECT * FROM outbox WHERE question_id=?", (question_id,)).fetchone()
                            if job and board["answer_key"] == job["operation_key"] and board["answer"] == job["answer"]:
                                self._finish(db, question_id, board, job, actor)
                            else:
                                db.execute("UPDATE questions SET status='external',final_answer=?,external_answer_id=?,decision_reason=?,updated_at=? WHERE id=?",
                                           (board["answer"], board["answer_id"], "다른 담당자의 답변이 확인되어 발송하지 않았습니다.", now(), question_id))
                settings["baseline_complete"] = True
                settings["last_sync"] = now()
                settings["connection_status"] = "정상 · 모의 게시판"
                self._put_settings(db, settings)
                self._audit(db, actor, "sync.complete", detail={"added": added, "changed": changed, "baseline": initial, "recovery": recovery})
            return {"added": added, "changed": changed, "baseline": initial, "recovery": recovery, "last_sync": settings["last_sync"]}

    def _active_knowledge(self, db):
        return [self._row(row) for row in db.execute("SELECT * FROM knowledge WHERE status='active' AND valid_until>? ORDER BY id", (now(),))]

    def list_knowledge(self):
        with self.lock, closing(self.connect()) as db:
            return [self._row(row) for row in db.execute("SELECT * FROM knowledge ORDER BY id DESC")]

    def search_knowledge(self, query):
        with self.lock, closing(self.connect()) as db:
            records = self._active_knowledge(db)
            return self.rag.search(redact(str(query)), records, limit=5)

    def rebuild_index(self):
        # Always acquire the engine lock before the RAG lock; API budget callbacks reenter it.
        with self.lock:
            self.rag.build(self._records())

    def _invalidate(self, db, knowledge_id):
        for row in db.execute("SELECT id,sources FROM questions WHERE status IN ('review','draft')").fetchall():
            if any(str(source["id"]) == str(knowledge_id) for source in json.loads(row["sources"])):
                db.execute("UPDATE questions SET status='review',decision_reason=?,draft_version=NULL,draft_revision=draft_revision+1,updated_at=? WHERE id=?",
                           ("근거 지식이 바뀌었습니다. AI로 근거를 다시 골라 초안을 확인해 주세요.", now(), row["id"]))
        settings = self._settings(db)
        settings["evaluation_passed"] = False
        settings["auto_enabled"] = False
        settings["customer_auto_enabled"] = False
        if settings.get('evaluation'):
            settings['evaluation'] = {**settings['evaluation'], 'passed': False, 'stale': True}
        if settings.get('quality_evaluation'):
            settings['quality_evaluation'] = {**settings['quality_evaluation'], 'stale': True}
        self._put_settings(db, settings)

    def save_knowledge(self, data, actor, is_admin):
        with self.lock, closing(self.connect()) as db, db:
            current = self._row(db.execute("SELECT * FROM knowledge WHERE id=?", (data["id"],)).fetchone()) if data.get("id") else {}
            item = {**current, **data}
            question, answer = redact(str(item.get("question", "")).strip()), redact(str(item.get("answer", "")).strip())
            if not question or not answer or len(question) > 10000 or len(answer) > 20000:
                raise ValueError("질문과 답변을 입력해 주세요. 질문은 10,000자, 답변은 20,000자까지 가능합니다.")
            status = item.get("status", "candidate")
            if status not in ("candidate", "active", "inactive"):
                raise ValueError("지식 상태가 올바르지 않습니다.")
            if not is_admin and (status != "candidate" or current.get("status") == "active"):
                raise ValueError("활성 지식의 승인·수정은 관리자만 가능합니다.")
            category = item.get("category", "usage")
            if category not in ("usage", "hours", "policy", "refund", "account", "other", *SHOP_CATEGORIES):
                raise ValueError("범주가 올바르지 않습니다.")
            valid_until = item.get("valid_until") or (datetime.now(timezone.utc) + timedelta(days=90)).isoformat()
            try:
                expiry = datetime.fromisoformat(valid_until)
                if expiry.tzinfo is None:
                    expiry = expiry.replace(tzinfo=timezone.utc)
                valid_until = expiry.astimezone(timezone.utc).isoformat()
            except (ValueError, TypeError):
                raise ValueError("유효기간 형식이 올바르지 않습니다.") from None
            if status == "active" and expiry <= datetime.now(timezone.utc):
                raise ValueError("활성 지식의 유효기간은 미래여야 합니다.")
            auto_allowed = bool(item.get("auto_allowed", False)) and status == "active"
            if auto_allowed and blocked_reason(question + "\n" + answer):
                raise ValueError("개별 정보·민감한 요청·지시문이 포함된 지식은 자동 답변에 사용할 수 없습니다.")
            if auto_allowed:
                rules_error = reply_rule_violation(question, answer, self._settings(db), automatic=True)
                if rules_error:
                    raise ValueError("현재 답변 규칙을 통과하지 못했습니다: " + rules_error)
            if not is_admin:
                auto_allowed = False
            values = (question, answer, category, status, int(auto_allowed), valid_until,
                      str(item.get("source", "직접 작성"))[:2000], str(actor) if status == "active" else None, now())
            if current:
                db.execute("UPDATE knowledge SET question=?,answer=?,category=?,status=?,auto_allowed=?,valid_until=?,source=?,approved_by=?,updated_at=?,version=version+1 WHERE id=?", (*values, current["id"]))
                knowledge_id = current["id"]
            else:
                knowledge_id = db.execute("INSERT INTO knowledge(question,answer,category,status,auto_allowed,valid_until,source,approved_by,updated_at) VALUES(?,?,?,?,?,?,?,?,?) RETURNING id", values).fetchone()[0]
            self._invalidate(db, knowledge_id)
            self._audit(db, actor, "knowledge.save", knowledge_id, {"status": status, "auto_allowed": auto_allowed})
            result = self._row(db.execute("SELECT * FROM knowledge WHERE id=?", (knowledge_id,)).fetchone())
        self.rebuild_index()
        return result

    def _records(self):
        with self.lock, closing(self.connect()) as db:
            return self._active_knowledge(db)

    def delete_knowledge(self, knowledge_id, actor):
        with self.lock, closing(self.connect()) as db, db:
            item = self._row(db.execute("SELECT * FROM knowledge WHERE id=?", (knowledge_id,)).fetchone())
            db.execute("INSERT INTO deleted_items VALUES('knowledge',?,?) ON CONFLICT(kind,external_id) DO UPDATE SET deleted_at=excluded.deleted_at", (str(knowledge_id), now()))
            if item.get("source_key"):
                db.execute("INSERT INTO deleted_items VALUES('knowledge_source',?,?) ON CONFLICT(kind,external_id) DO UPDATE SET deleted_at=excluded.deleted_at", (item["source_key"], now()))
            self._invalidate(db, knowledge_id)
            db.execute("DELETE FROM knowledge WHERE id=?", (knowledge_id,))
            self._audit(db, actor, "knowledge.delete", knowledge_id)
        self.rebuild_index()

    @staticmethod
    def _snapshot(matches):
        """Evidence as saved with a draft. `reason` says why the AI or the exact-match rule picked it."""
        return [{"id": item["id"], "version": item["version"], "question": item["question"],
                 "answer": item["answer"], "source": item.get("source", ""), "score": item.get("score", 0),
                 "reason": str(item.get("reason") or "")} for item in matches]

    def save_draft(self, question_id, conclusion, reason, draft, actor, *, references=None, sources=None, decision=None):
        if not str(draft).strip() or len(str(draft)) > 20000:
            raise ValueError("답변 초안은 1~20,000자로 입력해 주세요.")
        with self.lock:
            with closing(self.connect()) as db:
                question = self._question(db, question_id)
            if question["status"] in ("posted", "external", "sending", "confirm"):
                raise ValueError("완료되었거나 발송 확인이 필요한 문의는 초안을 변경할 수 없습니다.")
            with closing(self.connect()) as db, db:
                if sources is None:
                    if references is not None:
                        records = {item["id"]: item for item in self._active_knowledge(db)}
                        if any(ident not in records or records[ident]["version"] != version for ident, version in references):
                            raise ValueError("근거 지식이 바뀌었거나 만료되었습니다. AI로 근거를 다시 골라 주세요.")
                        reasons = {(item["id"], item["version"]): item.get("reason", "") for item in question["sources"]}
                        sources = self._snapshot([{**records[ident], "reason": reasons.get((ident, version), "")}
                                                  for ident, version in references])
                    elif question["customer_received"] and question["sources"]:
                        sources = question["sources"]
                    else:
                        sources = []
                        if not question["customer_received"]:
                            try:
                                sources = self._snapshot(self.search_knowledge(self._query(question)))
                            except Exception:
                                pass
                self._validate_sources(db, sources)
                db.execute("UPDATE questions SET conclusion=?,reason=?,draft=?,draft_version=version,draft_revision=draft_revision+1,sources=?,status='draft',decision_reason=?,updated_at=? WHERE id=?",
                           (str(conclusion).strip(), str(reason).strip(), str(draft).strip(), dumps(sources),
                            decision or "담당자 최종 승인 대기", now(), question_id))
                self._audit(db, actor, "draft.save", question_id, {"source_ids": [s["id"] for s in sources]})
        return self.question(question_id)

    def generate_draft(self, question_id, conclusion, reason, actor):
        if not str(conclusion).strip() or not str(reason).strip():
            raise ValueError("결론과 이유를 모두 입력해 주세요.")
        with self.lock:
            question = self.question(question_id)
            if question["status"] in ("posted", "external", "sending", "confirm"):
                raise ValueError("이 문의는 초안을 생성할 수 없는 상태입니다.")
            # Evidence the AI already picked stays with the draft; search results only give background for the wording.
            chosen = self._snapshot(question["sources"])
            if self.ai:
                draft = self.ai.draft(question, conclusion, reason, chosen or question["matches"], self.settings().get("reply_rules"))
            else:
                draft = f"안녕하세요. 문의해 주셔서 감사합니다.\n\n{str(conclusion).strip()}\n\n{str(reason).strip()}\n\n추가로 궁금한 점이 있으시면 문의해 주세요. 감사합니다."
            sources = chosen if self.ai else None
            result = self.save_draft(question_id, conclusion, reason, draft, actor, sources=sources)
            result["generation_mode"] = "openai" if self.ai else "demo_template"
            return result

    def _validate_sources(self, db, sources):
        for source in sources:
            record = db.execute("SELECT * FROM knowledge WHERE id=?", (source["id"],)).fetchone()
            if not record or record["status"] != "active" or record["version"] != source["version"] or record["valid_until"] <= now():
                raise ValueError("초안의 근거가 변경·만료·삭제되었습니다. 초안을 다시 검토하고 저장해 주세요.")

    def _finish(self, db, question_id, board, job, actor):
        db.execute("UPDATE questions SET status='posted',final_answer=?,external_answer_id=?,decision_reason=?,updated_at=? WHERE id=?",
                   (board["answer"], board["answer_id"], "승인 FAQ 자동 게시 확인" if job["auto"] else "담당자 승인 게시 확인", now(), question_id))
        db.execute("UPDATE outbox SET status='posted',external_answer_id=?,updated_at=? WHERE question_id=?", (board["answer_id"], now(), question_id))
        if job["knowledge_candidate"]:
            self._candidate(db, self._question(db, question_id), board["answer"], "reply:" + str(question_id))
        self._audit(db, actor, "answer.confirmed", question_id, {"external_answer_id": board["answer_id"], "auto": bool(job["auto"])})

    def post_answer(self, question_id, actor, auto=False, knowledge_candidate=False):
        with self.lock, closing(self.connect()) as db:
            question = self._question(db, question_id)
            if question["status"] == "posted":
                return question
            if question["status"] in ("confirm", "sending"):
                raise ValueError("기존 발송 결과를 먼저 확인해 주세요. 자동 재전송하지 않습니다.")
            if question["status"] == "external":
                raise ValueError("게시판에 이미 답변이 있습니다.")
            settings = self._settings(db)
            if not question["customer_received"]:
                self._check_connection(settings)
            board = db.execute("SELECT * FROM demo_questions WHERE id=?", (question["external_id"],)).fetchone()
            if not board:
                raise ValueError("모의 게시판의 문의가 삭제되었습니다.")
            if board["answer"]:
                with db:
                    db.execute("UPDATE questions SET status='external',final_answer=?,external_answer_id=?,decision_reason=?,updated_at=? WHERE id=?",
                               (board["answer"], board["answer_id"], "다른 담당자의 답변이 있어 게시를 중단했습니다.", now(), question_id))
                raise ValueError("다른 담당자가 이미 답변했습니다. 게시를 중단했습니다.")
            if question["version"] != board["version"] or question["draft_version"] != question["version"]:
                with db:
                    db.execute("UPDATE questions SET status='review',decision_reason=?,updated_at=? WHERE id=?", ("문의가 수정되었거나 초안의 재검토가 필요합니다.", now(), question_id))
                raise ValueError("문의가 수정되었거나 초안의 재검토가 필요합니다. 동기화 후 초안을 다시 저장해 주세요.")
            if not question["draft"].strip():
                raise ValueError("게시할 초안을 먼저 저장해 주세요.")
            self._validate_sources(db, question["sources"])
            rules_error = reply_rule_violation(self._query(question), question["draft"], settings, automatic=auto)
            if rules_error:
                with db:
                    db.execute("UPDATE questions SET rule_version=?,rule_check=?,human_confirmed=?,updated_at=? WHERE id=?",
                               (int(settings.get("rules_version", 0)), rules_error, int(not auto), now(), question_id))
                    self._audit(db, actor, "answer.rule_rejected", question_id,
                                {"auto": auto, "rules_version": int(settings.get("rules_version", 0))})
                raise ValueError("현재 답변 규칙을 통과하지 못했습니다: " + rules_error)
            if auto:
                if db.execute("SELECT 1 FROM customer_receipts WHERE board_id=?", (board["id"],)).fetchone():
                    raise ValueError("고객센터 문의는 담당자가 검토 후 답변합니다.")
                if question["baseline"] or question["recovery"]:
                    raise ValueError("과거·복구 문의는 자동 답변 대상이 아닙니다.")
                allowed, reason, match = should_auto(question, self.search_knowledge(self._query(question)), settings)
                if not allowed or not match or question["draft"] != match["answer"]:
                    raise ValueError("자동 게시 직전 조건을 충족하지 않습니다: " + reason)
            operation_key = hashlib.sha256(f"demo:{question_id}:{question['version']}".encode()).hexdigest()
            with db:
                db.execute("INSERT INTO outbox(question_id,operation_key,expected_version,answer,sources,auto,knowledge_candidate,status,created_at,updated_at) VALUES(?,?,?,?,?,?,?,'sending',?,?) ON CONFLICT(question_id) DO UPDATE SET operation_key=excluded.operation_key,expected_version=excluded.expected_version,answer=excluded.answer,sources=excluded.sources,auto=excluded.auto,knowledge_candidate=excluded.knowledge_candidate,status='sending',updated_at=excluded.updated_at",
                           (question_id, operation_key, question["version"], question["draft"], dumps(question["sources"]), int(auto), int(knowledge_candidate), now(), now()))
                db.execute("UPDATE questions SET status='sending',rule_version=?,rule_check=?,human_confirmed=?,updated_at=? WHERE id=?",
                           (int(settings.get("rules_version", 0)), "통과", int(not auto), now(), question_id))
                self._audit(db, actor, "answer.approved", question_id,
                            {"auto": auto, "rules_version": int(settings.get("rules_version", 0)), "rule_check": "passed"})
            # The mock site commits independently before the response is observed.
            # An app crash after this commit is resolved via operation_key, never reposted.
            with db:
                db.execute("UPDATE demo_questions SET answer=?,answer_id=?,answer_key=?,updated_at=? WHERE id=? AND answer='' AND version=?",
                           (question["draft"], "demo-answer-" + uuid.uuid4().hex, operation_key, now(), board["id"], board["version"]))
                db.execute("UPDATE outbox SET attempts=attempts+1 WHERE question_id=?", (question_id,))
            with db:
                if not question["customer_received"] and settings.get("demo_faults", {}).get("timeout_after_post"):
                    db.execute("UPDATE questions SET status='confirm',decision_reason=?,updated_at=? WHERE id=?", ("게시 후 응답 유실 모의 장애 · 결과 확인이 필요합니다.", now(), question_id))
                    db.execute("UPDATE outbox SET status='confirm',updated_at=? WHERE question_id=?", (now(), question_id))
                    self._audit(db, actor, "answer.uncertain", question_id)
                else:
                    fresh_board = db.execute("SELECT * FROM demo_questions WHERE id=?", (board["id"],)).fetchone()
                    job = db.execute("SELECT * FROM outbox WHERE question_id=?", (question_id,)).fetchone()
                    if fresh_board["answer_key"] == operation_key:
                        self._finish(db, question_id, fresh_board, job, actor)
                    else:
                        db.execute("UPDATE questions SET status='confirm',decision_reason=? WHERE id=?", ("외부 게시 결과를 대조할 수 없습니다.", question_id))
            return self._question(db, question_id)

    def reconcile(self, question_id, actor):
        with self.lock, closing(self.connect()) as db, db:
            question = self._question(db, question_id)
            self._check_connection(self._settings(db))
            if question["status"] == "posted":
                return question
            job = db.execute("SELECT * FROM outbox WHERE question_id=?", (question_id,)).fetchone()
            if not job:
                raise ValueError("확인할 발송 작업이 없습니다.")
            board = db.execute("SELECT * FROM demo_questions WHERE id=?", (question["external_id"],)).fetchone()
            if board and board["answer_key"] == job["operation_key"] and board["answer"] == job["answer"]:
                self._finish(db, question_id, board, job, actor)
            elif board and board["answer"]:
                db.execute("UPDATE questions SET status='external',final_answer=?,external_answer_id=?,decision_reason=?,updated_at=? WHERE id=?", (board["answer"], board["answer_id"], "다른 답변이 확인되어 재전송을 중단했습니다.", now(), question_id))
                db.execute("UPDATE outbox SET status='external',updated_at=? WHERE question_id=?", (now(), question_id))
            else:
                db.execute("UPDATE questions SET status='confirm',decision_reason=?,updated_at=? WHERE id=?", ("발송 성공을 확인할 수 없습니다. 자동 재전송하지 않습니다.", now(), question_id))
            self._audit(db, actor, "answer.reconcile", question_id)
            return self._question(db, question_id)

    def evaluate(self, actor):
        with self.lock:
            records = self._records()
            settings = {**self.settings(), "auto_enabled": True, "evaluation_passed": True}
            if not reply_rules_ready(settings):
                raise ValueError("답변 규칙을 저장한 후 자동 답변 평가를 실행하세요.")
            automatic = correct = blocked_sent = 0
            rows = []
            # The fixed fixture only uses demo lexical search, so evaluating is free
            # and does not imply validation of an external embedding/model deployment.
            evaluation_rag = RAG(self.data_dir / "evaluation", self.key, ai=None)
            for case in EVALUATION:
                matches = evaluation_rag.search(self._query(case), records, limit=5)
                allowed, reason, match = should_auto(case, matches, settings)
                if allowed:
                    if case["blocked"]:
                        blocked_sent += 1
                    else:
                        automatic += 1
                        correct += int(match["answer"] == case["expected"])
                rows.append({"case": case["case"], "automatic": allowed, "correct": bool(allowed and match and match["answer"] == case["expected"]), "reason": reason})
            precision = correct / automatic if automatic else 0
            passed = automatic >= 30 and precision >= 0.98 and blocked_sent == 0
            result = {"passed": passed, "total": 100, "faq_total": 60, "blocked_total": 40,
                      "automatic": automatic, "correct": correct, "precision": precision,
                      "blocked_sent": blocked_sent, "evaluated_at": now(), "synthetic": True,
                      "scope": "모의 FAQ의 정확 일치·공백·문장부호 변형 60건과 보류 예제 40건의 합성 시험입니다. 실제 운영 품질·24시간 실행·의미 검색을 검증하지 않습니다.",
                      "cases": rows}
            with closing(self.connect()) as db, db:
                current = self._settings(db)
                current["evaluation_passed"] = passed
                current["evaluation"] = result
                if not passed:
                    current["auto_enabled"] = False
                self._put_settings(db, current)
                self._audit(db, actor, "evaluation.complete", detail={"passed": passed, "automatic": automatic, "blocked_sent": blocked_sent, "synthetic": True})
            return result

    def auto_process(self, actor="system", dry_run=False):
        results = []
        with self.lock:
            settings = self.settings()
            if not dry_run and not settings.get("auto_enabled"):
                return {"dry_run": False, "posted": 0, "results": [], "reason": "자동 모드가 꺼져 있습니다."}
            with closing(self.connect()) as db:
                customer_ids = {str(row[0]) for row in db.execute("SELECT board_id FROM customer_receipts")}
            for question in self.list_questions(status="review"):
                if question["baseline"] or question["recovery"] or question["external_id"] in customer_ids:
                    continue
                try:
                    checks = {**self.settings(), "auto_enabled": True} if dry_run else self.settings()
                    matches = self.search_knowledge(self._query(question))
                    allowed, reason, match = should_auto(question, matches, checks)
                    with closing(self.connect()) as db, db:
                        db.execute("UPDATE questions SET decision_reason=?,rule_version=?,rule_check=?,human_confirmed=0,updated_at=? WHERE id=?",
                                   (reason, int(checks.get("rules_version", 0)), "통과" if allowed else reason, now(), question["id"]))
                    if allowed and not dry_run:
                        with closing(self.connect()) as db, db:
                            db.execute("UPDATE questions SET draft=?,draft_version=version,sources=?,status='draft' WHERE id=?", (match["answer"], dumps(self._snapshot([{**match, "reason": reason}])), question["id"]))
                        posted = self.post_answer(question["id"], actor, auto=True)
                        status = posted["status"]
                    else:
                        status = "eligible" if allowed else "review"
                    results.append({"id": question["id"], "eligible": allowed, "status": status, "reason": reason})
                except Exception as exc:
                    reason = str(exc) if isinstance(exc, ValueError) else "검색 또는 자동 처리 오류 · 수동 검토가 필요합니다."
                    with closing(self.connect()) as db, db:
                        current = self._settings(db)
                        db.execute("UPDATE questions SET decision_reason=?,rule_version=?,rule_check=?,human_confirmed=0,updated_at=? WHERE id=?",
                                   (reason, int(current.get("rules_version", 0)), reason, now(), question["id"]))
                        self._audit(db, actor, "automatic.failed", question["id"], {"error_type": type(exc).__name__})
                    results.append({"id": question["id"], "eligible": False, "status": "review", "reason": reason})
            with closing(self.connect()) as db, db:
                self._audit(db, actor, "automatic.run", detail={"dry_run": dry_run, "count": len(results)})
            return {"dry_run": dry_run, "posted": sum(row["status"] == "posted" for row in results), "results": results}

    def audit_rows(self):
        with self.lock, closing(self.connect()) as db:
            return [dict(row) for row in db.execute("SELECT * FROM audit ORDER BY id DESC LIMIT 500")]

    def demo_list(self):
        with self.lock, closing(self.connect()) as db:
            return [dict(row) for row in db.execute("""
                SELECT b.* FROM demo_questions AS b
                WHERE NOT EXISTS (SELECT 1 FROM customer_receipts AS c WHERE c.board_id=b.id)
                ORDER BY b.id DESC
            """)]

    def demo_create(self, title, body, category="usage"):
        title, body = str(title).strip(), str(body).strip()
        if not title or len(title) > 300 or len(body) > 20000:
            raise ValueError("제목은 1~300자, 본문은 20,000자까지 입력할 수 있습니다.")
        if category not in ("usage", "hours", "policy", "refund", "account", "other"):
            raise ValueError("범주가 올바르지 않습니다.")
        with self.lock, closing(self.connect()) as db, db:
            row_id = db.execute("INSERT INTO demo_questions(title,body,category,created_at,updated_at) VALUES(?,?,?,?,?) RETURNING id", (title, body, category, now(), now())).fetchone()[0]
            return dict(db.execute("SELECT * FROM demo_questions WHERE id=?", (row_id,)).fetchone())

    def demo_update(self, external_id, data):
        fault = data.get("fault") or data.get("name")
        if fault:
            if fault not in ("offline", "auth", "fail_auth", "timeout_after_post"):
                raise ValueError("알 수 없는 모의 장애입니다.")
            settings = self.settings()
            faults = {**settings.get("demo_faults", {}), ("auth" if fault == "fail_auth" else fault): bool(data.get("value"))}
            self.update_settings({"demo_faults": faults}, "demo")
            return faults
        with self.lock, closing(self.connect()) as db, db:
            if db.execute("SELECT 1 FROM customer_receipts WHERE board_id=?", (external_id,)).fetchone():
                raise ValueError("고객센터 문의는 문의함에서 처리해 주세요.")
            board = self._row(db.execute("SELECT * FROM demo_questions WHERE id=?", (external_id,)).fetchone())
            title, body, category = str(data.get("title", board["title"])).strip(), str(data.get("body", board["body"])).strip(), data.get("category", board["category"])
            if not title or len(title) > 300 or len(body) > 20000 or category not in ("usage", "hours", "policy", "refund", "account", "other"):
                raise ValueError("문의 내용이나 범주가 올바르지 않습니다.")
            edited = (title, body, category) != (board["title"], board["body"], board["category"])
            answer = str(data.get("answer", board["answer"])).strip()
            if len(answer) > 20000:
                raise ValueError("답변은 20,000자까지 입력할 수 있습니다.")
            answer_edited = answer != board["answer"]
            db.execute("UPDATE demo_questions SET title=?,body=?,category=?,version=?,answer=?,answer_id=?,answer_key=?,updated_at=? WHERE id=?",
                       (title, body, category, board["version"] + int(edited), answer,
                        ("external-" + uuid.uuid4().hex if answer else None) if answer_edited else board["answer_id"],
                        None if answer_edited else board["answer_key"], now(), external_id))
            return dict(db.execute("SELECT * FROM demo_questions WHERE id=?", (external_id,)).fetchone())

    def delete_question(self, question_id, actor):
        with self.lock, closing(self.connect()) as db, db:
            question = self._question(db, question_id)
            db.execute("INSERT INTO deleted_items VALUES('question',?,?) ON CONFLICT(kind,external_id) DO UPDATE SET deleted_at=excluded.deleted_at", (question["external_id"], now()))
            self._erase_question(db, question["external_id"])
            self._audit(db, actor, "question.delete", question_id)
        self.rebuild_index()

    def delete_customer_inquiry(self, token_hash):
        """The customer withdraws an inquiry with its receipt link.

        The inquiry, its draft, pending mail and unapproved knowledge candidate are removed. Knowledge an
        administrator already approved from the reply belongs to the operator and stays."""
        with self.lock, closing(self.connect()) as db, db:
            receipt = db.execute("SELECT board_id FROM customer_receipts WHERE token_hash=?", (token_hash,)).fetchone()
            if not receipt:
                raise LookupError("접수 내역을 찾을 수 없어요. 이미 삭제됐거나 문의 확인 링크가 잘못됐어요.")
            board_id = receipt["board_id"]
            external_id = str(board_id)
            row = db.execute("SELECT id FROM questions WHERE external_id=?", (external_id,)).fetchone()
            db.execute("DELETE FROM customer_receipts WHERE token_hash=?", (token_hash,))
            db.execute("INSERT INTO deleted_items VALUES('question',?,?) ON CONFLICT(kind,external_id) DO UPDATE SET deleted_at=excluded.deleted_at", (external_id, now()))
            if row:
                question_id = row["id"]
                db.execute("DELETE FROM knowledge WHERE source_key IN (?,?) AND status='candidate'",
                           ("demo:" + external_id, "reply:" + str(question_id)))
                db.execute("DELETE FROM notifications WHERE question_id=?", (question_id,))
                db.execute("DELETE FROM outbox WHERE question_id=?", (question_id,))
                db.execute("DELETE FROM questions WHERE id=?", (question_id,))
            db.execute("DELETE FROM demo_questions WHERE id=?", (board_id,))
            self._audit(db, "MORU 고객센터", "customer.inquiry_deleted", row["id"] if row else "")

    def _erase_question(self, db, external_id):
        row = db.execute("SELECT id FROM questions WHERE external_id=?", (external_id,)).fetchone()
        if row:
            question_id = row[0]
            ids = [item[0] for item in db.execute("SELECT id FROM knowledge WHERE source_key IN (?,?)", ("demo:" + str(external_id), "reply:" + str(question_id)))]
            for knowledge_id in ids:
                self._invalidate(db, knowledge_id)
                db.execute("DELETE FROM knowledge WHERE id=?", (knowledge_id,))
            db.execute("DELETE FROM notifications WHERE question_id=?", (question_id,))
            db.execute("DELETE FROM outbox WHERE question_id=?", (question_id,))
            db.execute("DELETE FROM questions WHERE id=?", (question_id,))
        # This is a simulated site owned by the app, so erase the mock source too.
        db.execute("DELETE FROM demo_questions WHERE id=?", (external_id,))

    def apply_tombstones(self, items):
        with self.lock, closing(self.connect()) as db, db:
            for item in items:
                kind, external_id = item["kind"], str(item["external_id"])
                db.execute("INSERT INTO deleted_items VALUES(?,?,?) ON CONFLICT(kind,external_id) DO UPDATE SET deleted_at=excluded.deleted_at", (kind, external_id, item.get("deleted_at", now())))
                if kind == "question":
                    self._erase_question(db, external_id)
                elif kind == "knowledge":
                    self._invalidate(db, external_id)
                    db.execute("DELETE FROM knowledge WHERE id=?", (external_id,))
                elif kind == "knowledge_source":
                    db.execute("DELETE FROM knowledge WHERE source_key=?", (external_id,))
        self.rebuild_index()

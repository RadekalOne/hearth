"""Conditional metadata-only migration with a durable per-record crash journal."""
import hashlib
import json
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from datetime import datetime, timezone


def fingerprint(content, metadata):
    protected = {k: v for k, v in metadata.items() if k != "category"}
    return hashlib.sha256(json.dumps({"content": content, "metadata": protected},
                                    sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()


class CategoryMigration:
    def __init__(self, collection, journal_path, lock, invalidate):
        self.collection, self.path = collection, str(journal_path)
        self.lock, self.invalidate = lock, invalidate
        with self.db() as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS category_migrations (
                    id TEXT PRIMARY KEY, payload_hash TEXT NOT NULL,
                    actor TEXT NOT NULL, created_at TEXT NOT NULL, rolled_back INTEGER NOT NULL DEFAULT 0);
                CREATE TABLE IF NOT EXISTS category_migration_rows (
                    migration_id TEXT NOT NULL, drawer_id TEXT NOT NULL,
                    data TEXT NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY(migration_id,drawer_id));
            """)
            columns = {r[1] for r in db.execute("PRAGMA table_info(category_migrations)")}
            for name in ("rollback_actor", "rolled_back_at"):
                if name not in columns:
                    db.execute(f"ALTER TABLE category_migrations ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")

    @contextmanager
    def db(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def validate(rows):
        if not isinstance(rows, list) or not rows or len(rows) > 500:
            raise ValueError("migration requires 1–500 reviewed rows")
        seen = set()
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError("migration rows must be objects")
            identifier = row.get("drawer_id")
            if not isinstance(identifier, str) or not re.fullmatch(r"drawer_[A-Za-z0-9_.-]{1,200}", identifier) or identifier in seen:
                raise ValueError("migration needs unique valid drawer ids")
            seen.add(identifier)
            if row.get("category") not in ("personal", "climate_central"):
                raise ValueError("only reviewed Personal or Climate Central rows can be assigned")
            if row.get("previous_category") not in ("", "personal", "climate_central"):
                raise ValueError("previous category is required")
            if not isinstance(row.get("fingerprint"), str) or not re.fullmatch(r"[0-9a-f]{64}", row["fingerprint"]):
                raise ValueError("protected record fingerprint is required")
            if not isinstance(row.get("source"), str) or not row["source"].strip() or len(row["source"]) > 2000:
                raise ValueError("each migration row requires review evidence")
        return rows

    def read(self, identifier):
        got = self.collection.get(ids=[identifier], include=["documents", "metadatas"])
        if not got["ids"]:
            return None
        return got["documents"][0], got["metadatas"][0]

    @staticmethod
    def conflict(row, current):
        if current is None:
            return "record missing"
        content, metadata = current
        if fingerprint(content, metadata) != row["fingerprint"]:
            return "content or protected metadata changed"
        if metadata.get("category", "") != row["previous_category"]:
            return "category changed"
        return ""

    def preview(self, rows):
        self.validate(rows)
        with self.lock:
            results = []
            for row in rows:
                reason = self.conflict(row, self.read(row["drawer_id"]))
                results.append({"drawer_id": row["drawer_id"], "category": row["category"],
                                "state": "conflict" if reason else "ready", "reason": reason})
        return {"ready": sum(r["state"] == "ready" for r in results),
                "conflicts": sum(r["state"] == "conflict" for r in results), "rows": results}

    def set_state(self, migration_id, identifier, state, reason=""):
        with self.db() as db:
            db.execute("UPDATE category_migration_rows SET state=?,reason=? WHERE migration_id=? AND drawer_id=?",
                       (state, reason, migration_id, identifier))

    def report(self, migration_id):
        with self.db() as db:
            rows = [dict(r) for r in db.execute("SELECT drawer_id,state,reason FROM category_migration_rows WHERE migration_id=?", (migration_id,))]
        return {"migration_id": migration_id, "applied": sum(r["state"] == "applied" for r in rows),
                "rolled_back": sum(r["state"] == "rolled_back" for r in rows),
                "conflicts": sum(r["state"] in {"conflict", "rollback_conflict"} for r in rows), "rows": rows}

    def apply(self, migration_id, rows, actor):
        self.validate(rows)
        if not isinstance(migration_id, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,128}", migration_id):
            raise ValueError("valid migration id required")
        payload_hash = hashlib.sha256(json.dumps(rows, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
        with self.lock:
            with self.db() as db:
                old = db.execute("SELECT * FROM category_migrations WHERE id=?", (migration_id,)).fetchone()
                if old:
                    if old["payload_hash"] != payload_hash:
                        raise ValueError("migration id already used with a different payload")
                    if old["rolled_back"]:
                        raise ValueError("migration was rolled back; use a new reviewed migration id")
                else:
                    db.execute("INSERT INTO category_migrations(id,payload_hash,actor,created_at,rolled_back) VALUES(?,?,?,?,0)",
                               (migration_id, payload_hash, actor, datetime.now(timezone.utc).isoformat()))
            for row in rows:
                identifier = row["drawer_id"]
                current = self.read(identifier)
                with self.db() as db:
                    journal = db.execute("SELECT * FROM category_migration_rows WHERE migration_id=? AND drawer_id=?", (migration_id, identifier)).fetchone()
                    if journal:
                        saved = json.loads(journal["data"])
                        state = journal["state"]
                    else:
                        reason = self.conflict(row, current)
                        saved = {**row, "previous_present": bool(current and "category" in current[1])}
                        state = "conflict" if reason else "pending"
                        db.execute("INSERT INTO category_migration_rows VALUES(?,?,?,?,?)",
                                   (migration_id, identifier, json.dumps(saved), state, reason))
                if state != "pending":
                    continue
                if current is None or fingerprint(*current) != saved["fingerprint"]:
                    self.set_state(migration_id, identifier, "conflict", "protected record changed after journaling")
                    continue
                if current[1].get("category", "") == saved["category"]:
                    # Recover a committed Chroma update whose journal acknowledgment
                    # was lost. Do not append or re-embed any content.
                    self.set_state(migration_id, identifier, "applied")
                    continue
                if current[1].get("category", "") != saved["previous_category"]:
                    self.set_state(migration_id, identifier, "conflict", "category changed after journaling")
                    continue
                try:
                    self.collection.update(ids=[identifier], metadatas=[{"category": saved["category"]}])
                finally:
                    self.invalidate()
                self.set_state(migration_id, identifier, "applied")
            return self.report(migration_id)

    def rollback(self, migration_id, actor):
        with self.lock:
            with self.db() as db:
                if not db.execute("SELECT 1 FROM category_migrations WHERE id=?", (migration_id,)).fetchone():
                    raise ValueError("migration not found")
                db.execute("UPDATE category_migrations SET rolled_back=1,rollback_actor=?,rolled_back_at=? WHERE id=? AND rolled_back=0",
                           (actor, datetime.now(timezone.utc).isoformat(), migration_id))
                rows = db.execute("SELECT * FROM category_migration_rows WHERE migration_id=?", (migration_id,)).fetchall()
            for journal in rows:
                if journal["state"] in {"conflict", "rolled_back"}:
                    continue
                row = json.loads(journal["data"])
                current = self.read(row["drawer_id"])
                if current is None or fingerprint(*current) != row["fingerprint"]:
                    self.set_state(migration_id, row["drawer_id"], "rollback_conflict", "protected record changed; review required")
                    continue
                category = current[1].get("category", "")
                if category not in {row["category"], row["previous_category"]}:
                    self.set_state(migration_id, row["drawer_id"], "rollback_conflict", "newer category retained")
                    continue
                try:
                    self.collection.update(ids=[row["drawer_id"]], metadatas=[{"category": row["previous_category"] if row["previous_present"] else None}])
                finally:
                    self.invalidate()
                self.set_state(migration_id, row["drawer_id"], "rolled_back")
            report = self.report(migration_id)
            report["rollback_actor"] = actor
            return report

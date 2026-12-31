"""State store: one SQLite file per world, versioned objects, an append-only event log, and send receipts.

  worlds    company / study / life. Each has its own file; nothing copies content from one to another.
  objects   goal, order, commitment, decision, evidence, window, mode, archive, scene, device … (kind is free text,
            the module that owns a kind validates it). `rev` goes up by one per write; a stale rev is refused.
  events    one row per change with the full object after it: history, audit and undo come from here
  receipts  one row per outside action (a card, a calendar entry …) by dedup key: intent first, then the result.
            An intent without a result after a crash is UNKNOWN: check the other side before sending again.

Tests and walkthroughs set PARTNER_STATE (folder), PARTNER_NOW (epoch or 'YYYY-MM-DD HH:MM') and
PARTNER_FAKE=<jsonl file> (outside actions are written there instead of being done).
"""
import contextlib
import json
import os
import sqlite3
import time
import uuid
from pathlib import Path

WORLDS = {"company": "公司", "study": "学业", "life": "生活"}
BOT_WORLD = {"ds": "company", "tele": "company", "aiinfra": "company", "assistant": None, "cuhk": "study", "medair": "study",
             "mail": "life", "juan": "life"}      # None: the front desk serves every world and must say which

SCHEMA = """
CREATE TABLE IF NOT EXISTS objects (
  id TEXT PRIMARY KEY, kind TEXT NOT NULL, status TEXT NOT NULL, title TEXT NOT NULL, rev INTEGER NOT NULL,
  data TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
CREATE INDEX IF NOT EXISTS objects_kind ON objects(kind, status);
CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, actor TEXT NOT NULL, action TEXT NOT NULL,
  object_id TEXT, rev INTEGER, data TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_object ON events(object_id, seq);
CREATE TABLE IF NOT EXISTS receipts (
  key TEXT PRIMARY KEY, at REAL NOT NULL, action TEXT NOT NULL, state TEXT NOT NULL
    CHECK(state IN ('intent','done','failed')), result TEXT, updated REAL NOT NULL);
"""


class Refused(Exception):
    """A rule said no. The message is plain Chinese and safe to show to Neal."""


class Stale(Refused):
    """Someone else changed the object first: read it again and decide again."""


def now():
    raw = os.environ.get("PARTNER_NOW")
    if not raw:
        return time.time()
    try:
        return float(raw)
    except ValueError:
        return time.mktime(time.strptime(raw, "%Y-%m-%d %H:%M"))


def root():
    return Path(os.environ.get("PARTNER_STATE") or
                Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "partner")


def check_world(world):
    if world not in WORLDS:
        raise Refused(f"要写明属于哪个世界：{'、'.join(f'{k}（{v}）' for k, v in WORLDS.items())}")
    return world


class Store:
    """with Store("company") as s: …  — one transaction: everything in the block is saved, or nothing."""

    def __init__(self, world, actor="partner"):
        self.world, self.actor = check_world(world), actor

    def __enter__(self):
        path = root() / f"{self.world}.db"
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        new = not path.exists()
        self.db = sqlite3.connect(path, timeout=20, isolation_level=None)
        if new:
            path.chmod(0o600)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA secure_delete=ON")   # 「忘掉」 also overwrites the freed pages
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, kind, exc, tb):
        try:
            if kind:
                with contextlib.suppress(sqlite3.Error):
                    self.db.execute("ROLLBACK")
            else:
                self.db.execute("COMMIT")
        finally:
            self.db.close()

    # --- objects
    def _row(self, r):
        return {**json.loads(r["data"]), "id": r["id"], "kind": r["kind"], "status": r["status"],
                "title": r["title"], "rev": r["rev"], "created": r["created"], "updated": r["updated"],
                "world": self.world}

    def _event(self, action, obj=None, **extra):
        self.db.execute("INSERT INTO events(at,actor,action,object_id,rev,data) VALUES (?,?,?,?,?,?)",
                        (now(), self.actor, action, (obj or {}).get("id"), (obj or {}).get("rev"),
                         json.dumps({"object": obj, **extra}, ensure_ascii=False)))

    def add(self, kind, title, status, **data):
        t = now()
        oid = f"{kind[:2]}-{uuid.uuid4().hex[:8]}"
        self.db.execute("INSERT INTO objects VALUES (?,?,?,?,?,?,?,?)",
                        (oid, kind, status, title.strip(), 1, json.dumps(data, ensure_ascii=False), t, t))
        obj = self.get(oid)
        self._event("add", obj)
        return obj

    def get(self, oid):
        r = self.db.execute("SELECT * FROM objects WHERE id=?", (oid,)).fetchone()
        if not r:
            raise Refused(f"没有这一条：{oid}")
        return self._row(r)

    def find(self, kind=None, status=None, **match):
        q, a = "SELECT * FROM objects WHERE 1=1", []
        if kind:
            q, a = q + " AND kind=?", a + [kind]
        if status:
            many = [status] if isinstance(status, str) else list(status)
            q, a = q + f" AND status IN ({','.join('?' * len(many))})", a + many
        rows = [self._row(r) for r in self.db.execute(q + " ORDER BY created", a)]
        return [o for o in rows if all(o.get(k) == v for k, v in match.items())]

    def update(self, obj, action="update", status=None, title=None, note=None, **changes):
        """obj: what the caller read (its rev is checked). changes: fields to set; None removes a field."""
        cur = self.get(obj["id"])
        if cur["rev"] != obj["rev"]:
            raise Stale(f"「{cur['title']}」刚被改过，请重新读一遍再改")
        meta = {"id", "kind", "status", "title", "rev", "created", "updated", "world"}
        data = {k: v for k, v in cur.items() if k not in meta}
        data.update(changes)
        data = {k: v for k, v in data.items() if v is not None}
        self.db.execute("UPDATE objects SET status=?, title=?, rev=rev+1, data=?, updated=? WHERE id=?",
                        (status or cur["status"], title or cur["title"], json.dumps(data, ensure_ascii=False), now(),
                         cur["id"]))
        new = self.get(cur["id"])
        self._event(action, new, note=note, was=cur["status"])
        return new

    def forget(self, oid):
        """Neal said 「忘掉」: the object and every copy of its content in the history go; only the fact stays."""
        cur = self.get(oid)
        self.db.execute("DELETE FROM objects WHERE id=?", (oid,))
        self.db.execute("UPDATE events SET data='{}' WHERE object_id=?", (oid,))
        self._event("forget", {"id": oid, "rev": cur["rev"]})

    def log(self, action, **data):
        """An event that is not about one object (an interruption, a missed chance, a drill …)."""
        self._event(action, None, **data)

    def history(self, oid=None, action=None, since=0):
        q, a = "SELECT * FROM events WHERE at>=?", [since]
        if oid:
            q, a = q + " AND object_id=?", a + [oid]
        if action:
            q, a = q + " AND action=?", a + [action]
        return [{**json.loads(r["data"]), "seq": r["seq"], "at": r["at"], "actor": r["actor"], "action": r["action"],
                 "object_id": r["object_id"], "rev": r["rev"]} for r in self.db.execute(q + " ORDER BY seq", a)]

    # --- receipts
    def receipt(self, key):
        r = self.db.execute("SELECT * FROM receipts WHERE key=?", (key,)).fetchone()
        return dict(r) if r else None


def once(world, key, action, do, verify=None, actor="partner"):
    """Do one outside action at most once. do() -> (ok, result). Returns ("done"|"failed"|"unknown"|"already", result).

    The intent is committed before do() runs. After a crash the intent is still there: verify(key) -> True (it did
    happen), False (it did not, so it is done now) or None (can't tell: stays unknown, a person decides)."""
    with Store(world, actor) as s:
        r = s.receipt(key)
        if r and r["state"] == "done":
            return "already", r["result"]
        crashed = bool(r and r["state"] == "intent")
    if crashed:
        seen = verify(key) if verify else None
        if seen is None:
            return "unknown", None
        if seen:
            _settle(world, actor, key, "done", "verified")
            return "already", "verified"
    with Store(world, actor) as s:
        t = now()
        got = s.db.execute("INSERT INTO receipts VALUES (?,?,?,'intent',NULL,?) ON CONFLICT(key) DO UPDATE SET "
                           "state='intent', updated=excluded.updated WHERE state='failed' OR ?",
                           (key, t, action, t, crashed)).rowcount
        if not got:
            return "unknown", None      # another process is doing it right now
    ok, result = do()
    _settle(world, actor, key, "done" if ok else "failed", result)
    return ("done" if ok else "failed"), result


def _settle(world, actor, key, state, result):
    with Store(world, actor) as s:
        s.db.execute("UPDATE receipts SET state=?, result=?, updated=? WHERE key=?",
                     (state, None if result is None else str(result)[:2000], now(), key))
        s._event("receipt", None, key=key, state=state)


def fake(kind, **data):
    """In a test or walkthrough, record an outside action and return True; False means: really do it."""
    path = os.environ.get("PARTNER_FAKE")
    if not path:
        if os.environ.get("PARTNER_STATE") or os.environ.get("PARTNER_NOW"):
            raise RuntimeError("PARTNER_STATE/PARTNER_NOW without PARTNER_FAKE: refusing to act on the real world")
        return False
    with open(path, "a") as f:
        f.write(json.dumps({"at": now(), "kind": kind, **data}, ensure_ascii=False) + "\n")
    return True

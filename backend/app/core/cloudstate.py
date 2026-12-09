"""Optional shared state for serverless hosting (Vercel) using Firebase Firestore over REST.

Why: on Vercel every request can run on a different short-lived copy of the API, and each copy has its own
SQLite file in /tmp. A chat started on one copy would then be "Unknown session" on the next.

How: the Data Pack is the same on every copy (it is re-seeded from the CSV files), so only the dynamic part of one
customer's data is shared: wallet balance, sessions, recent messages, bookings, wallet ledger, memory, session
working state, pending confirmations and support handoffs. Before a request touches a customer, that customer's
snapshot is restored from Firestore if a newer one exists; after a change it is saved back.

It switches on only when FIRESTORE_PROJECT_ID and FIRESTORE_API_KEY are set. Otherwise every function here does
nothing and the app behaves exactly as before (local runs and tests are unaffected). If Firestore is unreachable the
request continues on local data and a warning is logged.

Optional STATE_SECRET: snapshots are signed with HMAC-SHA256, and unsigned or tampered snapshots are ignored, so the
Firestore document can be public without letting anyone forge a wallet balance.
"""
import base64
import hashlib
import hmac
import json
import logging
import os
import re
import zlib
from contextlib import contextmanager
from datetime import datetime, timezone

import requests

from backend.app.core.db import get_conn, one, rows

log = logging.getLogger("sahulat.cloudstate")

COLLECTION = "sahulat_state"
SESSION_ID = re.compile(r"^S-(C\d+)-")
MAX_SESSIONS, MAX_MESSAGES, MAX_LEDGER = 10, 80, 200

_store = None                 # tests inject a fake store here
_seen: dict[str, int] = {}    # customer id -> snapshot version this copy last imported or exported
_last_hash: dict[str, str] = {}


# --------------------------------------------------------------- remote store

class FirestoreStore:
    """One document per customer: fields version (integer), payload (string), updated (string)."""

    def __init__(self, project: str, api_key: str):
        self.base = f"https://firestore.googleapis.com/v1/projects/{project}/databases/(default)/documents/{COLLECTION}"
        self.key = api_key

    def get(self, cid: str):
        r = requests.get(f"{self.base}/{cid}", params={"key": self.key}, timeout=8)
        if r.status_code == 404:
            return None
        r.raise_for_status()
        f = r.json().get("fields", {})
        return int(f["version"]["integerValue"]), f["payload"]["stringValue"]

    def put(self, cid: str, version: int, payload: str) -> None:
        body = {"fields": {"version": {"integerValue": str(version)}, "payload": {"stringValue": payload},
                           "updated": {"stringValue": datetime.now(timezone.utc).isoformat(timespec="seconds")}}}
        r = requests.patch(f"{self.base}/{cid}", params={"key": self.key}, json=body, timeout=8)
        r.raise_for_status()


def _get_store():
    if _store is not None:
        return _store
    project, key = os.getenv("FIRESTORE_PROJECT_ID"), os.getenv("FIRESTORE_API_KEY")
    return FirestoreStore(project, key) if project and key else None


def enabled() -> bool:
    return _get_store() is not None


def customer_of_session(session_id: str | None) -> str | None:
    """Session ids look like S-C00002-1a2b3c4d, so the customer can be found without a lookup."""
    m = SESSION_ID.match(session_id or "")
    return m.group(1) if m else None


# ------------------------------------------------------------ pack / unpack

def _secret() -> bytes | None:
    s = os.getenv("STATE_SECRET")
    return s.encode() if s else None


def _pack(state: dict) -> str:
    body = base64.b64encode(zlib.compress(json.dumps(state, ensure_ascii=False, default=str).encode())).decode()
    secret = _secret()
    sig = hmac.new(secret, body.encode(), hashlib.sha256).hexdigest() if secret else ""
    return f"{sig}.{body}"


def _unpack(payload: str) -> dict | None:
    sig, _, body = payload.partition(".")
    secret = _secret()
    if secret and not hmac.compare_digest(sig, hmac.new(secret, body.encode(), hashlib.sha256).hexdigest()):
        log.warning("snapshot ignored: signature does not match")
        return None
    try:
        return json.loads(zlib.decompress(base64.b64decode(body)))
    except Exception:
        log.warning("snapshot ignored: unreadable")
        return None


# ------------------------------------------------------------ export / import

def _marks(n: int) -> str:
    return ",".join("?" * n)


def export_state(cid: str) -> dict | None:
    with get_conn() as c:
        cust = one(c, "SELECT wallet_balance FROM customers WHERE id=?", (cid,))
        if not cust:
            return None
        sessions = rows(c, "SELECT * FROM sessions WHERE customer_id=? ORDER BY created_at DESC LIMIT ?", (cid, MAX_SESSIONS))
        sids = [s["id"] for s in sessions]
        st = {"v": 1, "wallet": cust["wallet_balance"], "sessions": sessions, "messages": [], "session_state": [], "pending": []}
        if sids:
            m = _marks(len(sids))
            st["messages"] = list(reversed(rows(c, f"SELECT session_id, role, content, agent, created_at FROM messages "
                                                   f"WHERE session_id IN ({m}) ORDER BY id DESC LIMIT ?", (*sids, MAX_MESSAGES))))
            st["session_state"] = rows(c, f"SELECT * FROM session_state WHERE session_id IN ({m})", tuple(sids))
            st["pending"] = rows(c, f"SELECT * FROM pending_actions WHERE session_id IN ({m})", tuple(sids))
        st["bookings"] = rows(c, "SELECT * FROM bookings WHERE customer_id=?", (cid,))
        st["ledger"] = list(reversed(rows(c, "SELECT customer_id, session_id, booking_id, kind, amount, balance_after, created_at "
                                              "FROM wallet_ledger WHERE customer_id=? ORDER BY id DESC LIMIT ?", (cid, MAX_LEDGER))))
        st["memory"] = rows(c, "SELECT * FROM memory WHERE customer_id=?", (cid,))
        st["handoffs"] = rows(c, "SELECT * FROM handoffs WHERE customer_id=?", (cid,))
        return st


def _insert(c, table: str, row: dict, drop: tuple = ()) -> None:
    """Insert one row, keeping only real column names (the snapshot is untrusted input); values are parameters."""
    valid = {r["name"] for r in c.execute(f"PRAGMA table_info({table})").fetchall()}
    data = {k: v for k, v in row.items() if k in valid and k not in drop}
    if not data:
        return
    cols = ",".join(data)
    c.execute(f"INSERT OR REPLACE INTO {table} ({cols}) VALUES ({_marks(len(data))})", tuple(data.values()))


def import_state(cid: str, st: dict) -> None:
    if not isinstance(st, dict) or st.get("v") != 1:
        return
    with get_conn() as c:
        if not one(c, "SELECT 1 AS x FROM customers WHERE id=?", (cid,)):
            return
        # forget this copy's view of the customer, then load the snapshot
        c.execute("UPDATE availability SET is_booked=0 WHERE id IN (SELECT slot_id FROM bookings WHERE customer_id=? AND status='confirmed')", (cid,))
        old = [r["id"] for r in rows(c, "SELECT id FROM sessions WHERE customer_id=?", (cid,))]
        for sid in old:
            for t in ("messages", "session_state", "pending_actions"):
                c.execute(f"DELETE FROM {t} WHERE session_id=?", (sid,))
        for t in ("sessions", "bookings", "wallet_ledger", "memory", "handoffs"):
            c.execute(f"DELETE FROM {t} WHERE customer_id=?", (cid,))
        c.execute("UPDATE customers SET wallet_balance=? WHERE id=?", (max(0.0, float(st.get("wallet", 0))), cid))
        own_sessions = set()
        for s in st.get("sessions", []):
            s["customer_id"] = cid                       # a snapshot can only ever write its own customer
            own_sessions.add(s.get("id"))
            _insert(c, "sessions", s)
        for m in st.get("messages", []):
            if m.get("session_id") in own_sessions:
                _insert(c, "messages", m, drop=("id",))
        for r in st.get("session_state", []):
            if r.get("session_id") in own_sessions:
                _insert(c, "session_state", r)
        for r in st.get("pending", []):
            if r.get("session_id") in own_sessions:
                _insert(c, "pending_actions", r)
        for b in st.get("bookings", []):
            b["customer_id"] = cid
            _insert(c, "bookings", b)
            if b.get("status") == "confirmed":
                c.execute("UPDATE availability SET is_booked=1 WHERE id=?", (b.get("slot_id"),))
        for r in st.get("ledger", []):
            r["customer_id"] = cid
            _insert(c, "wallet_ledger", r, drop=("id",))
        for r in st.get("memory", []):
            r["customer_id"] = cid
            _insert(c, "memory", r)
        for r in st.get("handoffs", []):
            r["customer_id"] = cid
            _insert(c, "handoffs", r)


# ------------------------------------------------------------ public helpers

def pull(cid: str | None) -> None:
    """Restore the customer's snapshot if Firestore has a newer one than this copy."""
    store = _get_store()
    if not store or not cid:
        return
    try:
        got = store.get(cid)
        if got is None:
            return
        version, payload = got
        if _seen.get(cid) == version:
            return
        state = _unpack(payload)
        if state is not None:
            import_state(cid, state)
            _seen[cid] = version
            _last_hash[cid] = hashlib.sha256(_pack(export_state(cid) or {}).encode()).hexdigest()
    except Exception as e:
        log.warning(f"cloud state pull failed for {cid}: {type(e).__name__}")


def push(cid: str | None) -> None:
    """Save the customer's snapshot to Firestore if it changed."""
    store = _get_store()
    if not store or not cid:
        return
    try:
        state = export_state(cid)
        if state is None:
            return
        payload = _pack(state)
        digest = hashlib.sha256(payload.encode()).hexdigest()
        if _last_hash.get(cid) == digest:
            return
        remote = store.get(cid)
        version = max(_seen.get(cid, 0), remote[0] if remote else 0) + 1
        store.put(cid, version, payload)
        _seen[cid], _last_hash[cid] = version, digest
    except Exception as e:
        log.warning(f"cloud state push failed for {cid}: {type(e).__name__}")


@contextmanager
def synced(cid: str | None, write: bool = True):
    """Wrap a request: restore before, save after (skipped when the request raised)."""
    pull(cid)
    yield
    if write:
        push(cid)

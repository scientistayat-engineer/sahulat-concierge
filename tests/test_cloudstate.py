"""Shared state between two serverless copies of the API (each with its own SQLite file), using a fake Firestore."""
import os
import tempfile
import unittest

from backend.app.core.config import settings

_tmp = tempfile.mkdtemp()
settings.log_dir = os.path.join(_tmp, "logs")
DB_A, DB_B = os.path.join(_tmp, "a.db"), os.path.join(_tmp, "b.db")
settings.db_path = DB_A

from backend.app.core import cloudstate, db          # noqa: E402
from backend.app.services import memory, seed        # noqa: E402

CID = "C00002"


class MemoryStore:
    """Stands in for Firestore: one (version, payload) per customer."""
    def __init__(self):
        self.docs, self.puts = {}, 0

    def get(self, cid):
        return self.docs.get(cid)

    def put(self, cid, version, payload):
        self.docs[cid] = (version, payload)
        self.puts += 1


class Copy:
    """One 'serverless instance': its own database file and its own record of what it has seen."""
    def __init__(self, path):
        self.path, self.seen, self.hash = path, {}, {}

    def __enter__(self):
        settings.db_path = self.path
        self._saved = (cloudstate._seen, cloudstate._last_hash)
        cloudstate._seen, cloudstate._last_hash = self.seen, self.hash
        return self

    def __exit__(self, *a):
        cloudstate._seen, cloudstate._last_hash = self._saved


def free_slot():
    with db.get_conn() as c:
        return db.one(c, "SELECT id, provider_id FROM availability WHERE is_booked=0 ORDER BY id LIMIT 1")


def book(session_id, slot, price=1500.0):
    """What a confirmed booking leaves behind: booking row, wallet debit, ledger line, claimed slot."""
    with db.get_conn() as c:
        c.execute("INSERT INTO bookings (id, customer_id, session_id, provider_id, slot_id, category, service_name, slot_date, slot_time,"
                  " service_area, price, status, created_at) VALUES ('BK-TEST1',?,?,?,?,'home','Plumber','2026-12-10','13:00','Gulshan',?,'confirmed','2026-12-09T10:00:00')",
                  (CID, session_id, slot["provider_id"], slot["id"], price))
        c.execute("UPDATE customers SET wallet_balance = wallet_balance - ? WHERE id=?", (price, CID))
        bal = db.one(c, "SELECT wallet_balance AS b FROM customers WHERE id=?", (CID,))["b"]
        c.execute("INSERT INTO wallet_ledger (customer_id, session_id, booking_id, kind, amount, balance_after, created_at) VALUES (?,?,?,?,?,?,?)",
                  (CID, session_id, "BK-TEST1", "booking_charge", -price, bal, "2026-12-09T10:00:00"))
        c.execute("UPDATE availability SET is_booked=1 WHERE id=?", (slot["id"],))


def wallet():
    with db.get_conn() as c:
        return db.one(c, "SELECT wallet_balance AS b FROM customers WHERE id=?", (CID,))["b"]


class CloudStateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        for path in (DB_A, DB_B):
            settings.db_path = path
            db.init_db()
            seed.seed_if_empty()
        cls.A, cls.B = Copy(DB_A), Copy(DB_B)

    def setUp(self):
        cloudstate._store = MemoryStore()
        os.environ.pop("STATE_SECRET", None)
        self.A.seen.clear(); self.B.seen.clear(); self.A.hash.clear(); self.B.hash.clear()
        for path in (DB_A, DB_B):                    # clean slate for the customer on both copies
            settings.db_path = path
            with db.get_conn() as c:
                c.execute("UPDATE availability SET is_booked=0 WHERE id IN (SELECT slot_id FROM bookings WHERE customer_id=?)", (CID,))
                for t in ("messages", "session_state", "pending_actions"):
                    c.execute(f"DELETE FROM {t} WHERE session_id IN (SELECT id FROM sessions WHERE customer_id=?)", (CID,))
                for t in ("sessions", "bookings", "wallet_ledger", "memory"):
                    c.execute(f"DELETE FROM {t} WHERE customer_id=?", (CID,))
                c.execute("UPDATE customers SET wallet_balance=25000 WHERE id=?", (CID,))

    @classmethod
    def tearDownClass(cls):
        cloudstate._store = None

    def test_disabled_without_firebase_settings(self):
        cloudstate._store = None
        for k in ("FIRESTORE_PROJECT_ID", "FIRESTORE_API_KEY"):
            os.environ.pop(k, None)
        self.assertFalse(cloudstate.enabled())
        cloudstate.pull(CID); cloudstate.push(CID)            # must be harmless no-ops

    def test_session_id_carries_the_customer(self):
        with self.A:
            s = memory.create_session(CID)
        self.assertEqual(cloudstate.customer_of_session(s["id"]), CID)
        self.assertIsNone(cloudstate.customer_of_session("garbage"))

    def test_session_started_on_copy_a_is_known_on_copy_b(self):
        with self.A:
            with cloudstate.synced(CID):
                s = memory.create_session(CID)
                memory.add_message(s["id"], "user", "I need a plumber")
        with self.B:
            self.assertIsNone(memory.get_session(s["id"]))                    # the Vercel problem
            cloudstate.pull(cloudstate.customer_of_session(s["id"]))
            self.assertEqual(memory.get_session(s["id"])["customer_id"], CID)
            self.assertEqual(memory.recent_messages(s["id"], 10)[0]["content"], "I need a plumber")

    def test_booking_wallet_and_slot_follow_the_customer(self):
        with self.A:
            with cloudstate.synced(CID):
                s = memory.create_session(CID)
                slot = free_slot()
                book(s["id"], slot)
        with self.B:
            cloudstate.pull(CID)
            self.assertEqual(wallet(), 23500)
            with db.get_conn() as c:
                self.assertEqual(db.one(c, "SELECT status FROM bookings WHERE id='BK-TEST1'")["status"], "confirmed")
                self.assertEqual(db.one(c, "SELECT is_booked AS b FROM availability WHERE id=?", (slot["id"],))["b"], 1)
                self.assertEqual(len(db.rows(c, "SELECT * FROM wallet_ledger WHERE customer_id=?", (CID,))), 1)

    def test_changes_made_on_copy_b_come_back_to_copy_a(self):
        with self.A:
            with cloudstate.synced(CID):
                s = memory.create_session(CID)
                slot = free_slot()
                book(s["id"], slot)
        with self.B:
            with cloudstate.synced(CID):
                with db.get_conn() as c:
                    c.execute("UPDATE bookings SET status='cancelled' WHERE id='BK-TEST1'")
                    c.execute("UPDATE availability SET is_booked=0 WHERE id=?", (slot["id"],))
                    c.execute("UPDATE customers SET wallet_balance=25000 WHERE id=?", (CID,))
        with self.A:
            cloudstate.pull(CID)
            self.assertEqual(wallet(), 25000)
            with db.get_conn() as c:
                self.assertEqual(db.one(c, "SELECT status FROM bookings WHERE id='BK-TEST1'")["status"], "cancelled")
                self.assertEqual(db.one(c, "SELECT is_booked AS b FROM availability WHERE id=?", (slot["id"],))["b"], 0)

    def test_unchanged_state_is_not_written_again(self):
        with self.A:
            with cloudstate.synced(CID):
                memory.create_session(CID)
            puts = cloudstate._store.puts
            with cloudstate.synced(CID):
                pass
            self.assertEqual(cloudstate._store.puts, puts)

    def test_signed_snapshot_cannot_be_forged(self):
        os.environ["STATE_SECRET"] = "unit-test-secret"
        with self.A:
            with cloudstate.synced(CID):
                memory.create_session(CID)
        version, payload = cloudstate._store.docs[CID]
        forged = cloudstate._pack({"v": 1, "wallet": 999999, "sessions": []}).split(".", 1)[1]
        cloudstate._store.docs[CID] = (version + 1, "0" * 64 + "." + forged)       # right shape, wrong signature
        with self.B:
            cloudstate.pull(CID)
            self.assertEqual(wallet(), 25000)

    def test_snapshot_cannot_inject_columns_or_other_customers(self):
        evil = {"v": 1, "wallet": 100, "sessions": [{"id": "S-C00002-evil0001", "customer_id": "C00001", "created_at": "x", "language": "en", "pwn); DROP TABLE customers;--": 1}],
                "messages": [], "bookings": [{"id": "BK-EVIL", "customer_id": "C00001", "session_id": "x", "provider_id": "P0001", "slot_id": 1, "category": "home",
                                              "service_name": "x", "slot_date": "d", "slot_time": "t", "service_area": "a", "price": 1, "status": "cancelled", "created_at": "x"}]}
        with self.B:
            cloudstate.import_state(CID, evil)
            with db.get_conn() as c:
                self.assertEqual(db.one(c, "SELECT customer_id FROM sessions WHERE id='S-C00002-evil0001'")["customer_id"], CID)
                self.assertEqual(db.one(c, "SELECT customer_id FROM bookings WHERE id='BK-EVIL'")["customer_id"], CID)
                self.assertGreater(db.one(c, "SELECT COUNT(*) AS n FROM customers")["n"], 100)       # table still there

    def test_firestore_outage_does_not_break_the_request(self):
        class Down(MemoryStore):
            def get(self, cid): raise ConnectionError("offline")
            def put(self, cid, v, p): raise ConnectionError("offline")
        cloudstate._store = Down()
        with self.A:
            with cloudstate.synced(CID):
                s = memory.create_session(CID)
            self.assertIsNotNone(memory.get_session(s["id"]))


if __name__ == "__main__":
    unittest.main()

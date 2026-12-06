"""Load the official Sahulat Data Pack (data/raw/) into SQLite.

Everything comes from the pack as-is except two things the pack does not contain,
and both are generated deterministically:
  * wallet balance per customer (the pack has no wallet data)
  * a provider's quoted price. The pack gives a price RANGE per service, so the quote
    is the median of what that provider actually charged in the pack's past bookings
    (rounded to PKR 50). Providers with too little history fall back to a seeded
    position inside the range. The provider still confirms the final quote.

Each table is loaded only when it is empty, so re-running is safe.
"""
import csv
import random
import statistics

from openpyxl import load_workbook

from backend.app.core.config import ROOT
from backend.app.core.db import get_conn, one

PACK = ROOT / "data" / "raw"

AREAS = ["Clifton", "DHA", "FB Area", "Gulistan-e-Johar", "Gulshan-e-Iqbal", "Korangi", "Lyari", "Malir",
         "Nazimabad", "North Nazimabad", "PECHS", "Saddar"]

CATEGORY = {"Home Services": "home", "Health": "health", "Bills & Top-ups": "bills", "Education": "education"}
LANGUAGE = {"English": "en", "Roman Urdu": "roman_ur", "Urdu": "ur"}

# Customers offered in the demo switcher (wallet overrides make the demo scenarios possible).
DEMO_WALLETS = {"C00002": 25000, "C00001": 18000, "C00003": 1500}

MIN_HISTORY_FOR_QUOTE = 5


def _read(name: str) -> list[dict]:
    with (PACK / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _read_xlsx(name: str) -> list[dict]:
    wb = load_workbook(PACK / name, read_only=True, data_only=True)
    ws = wb.active
    it = ws.iter_rows(values_only=True)
    header = [str(h).strip() for h in next(it)]
    return [dict(zip(header, row)) for row in it if any(c is not None for c in row)]


def _count(conn, table: str) -> int:
    return one(conn, f"SELECT COUNT(*) AS c FROM {table}")["c"]


def _wallet(customer_id: str) -> int:
    if customer_id in DEMO_WALLETS:
        return DEMO_WALLETS[customer_id]
    return random.Random(customer_id).randrange(2000, 40001, 500)


def _quote(provider_id: str, lo: float, hi: float, history: list[float]) -> int:
    if len(history) >= MIN_HISTORY_FOR_QUOTE:
        q = round(statistics.median(history) / 50.0) * 50
        return int(min(max(q, lo), hi))
    frac = random.Random(provider_id).uniform(0.1, 0.9)
    return int(round((lo + (hi - lo) * frac) / 50.0) * 50)


# ----------------------------------------------------------------- loaders

def _load_catalogue(conn, bookings: list[dict]) -> None:
    services = {}
    for s in _read("services.csv"):
        services[s["service_id"]] = s
        conn.execute("INSERT INTO services VALUES (?,?,?,?,?)",
                     (s["service_id"], CATEGORY[s["category"]], s["service_name"],
                      float(s["min_price_pkr"]), float(s["max_price_pkr"])))

    conn.executemany(
        "INSERT INTO customers VALUES (?,?,?,?,?,?,?)",
        [(c["customer_id"], c["full_name"].strip(), c["email"].strip(), c["phone"].strip(), c["area"].strip(),
          LANGUAGE.get(c["preferred_language"].strip(), "en"), _wallet(c["customer_id"]))
         for c in _read("customers.csv")])

    history: dict[str, list[float]] = {}
    for b in bookings:
        if b["quoted_price_pkr"]:
            history.setdefault(b["provider_id"], []).append(float(b["quoted_price_pkr"]))

    for p in _read("providers.csv"):
        s = services[p["service_id"]]
        conn.execute("INSERT INTO providers VALUES (?,?,?,?,?,?,?,?)",
                     (p["provider_id"], p["provider_name"].strip(), p["service_id"], CATEGORY[p["category"]],
                      float(p["rating_avg"]), int(p["years_experience"]),
                      _quote(p["provider_id"], float(s["min_price_pkr"]), float(s["max_price_pkr"]),
                             history.get(p["provider_id"], [])),
                      1 if p["verified"].strip().lower() == "true" else 0))
        for area in p["areas_served"].split(";"):
            conn.execute("INSERT OR IGNORE INTO provider_areas VALUES (?,?)", (p["provider_id"], area.strip()))

    conn.executemany(
        "INSERT OR IGNORE INTO availability (provider_id, slot_date, slot_time, is_booked) VALUES (?,?,?,0)",
        [(a["provider_id"], a["date"], a["slot"]) for a in _read("provider_availability.csv")])


def _load_history(conn, bookings: list[dict]) -> None:
    conn.executemany(
        "INSERT INTO past_bookings (id, customer_id, provider_id, service_id, area, scheduled_for, status,"
        " quoted_price, booked_at, channel) VALUES (?,?,?,?,?,?,?,?,?,?)",
        [(b["booking_id"], b["customer_id"], b["provider_id"], b["service_id"], b["area"], b["scheduled_for"],
          b["status"], float(b["quoted_price_pkr"] or 0), b["booked_at"], b["channel"]) for b in bookings])


def _load_reviews(conn, owner: dict[str, dict]) -> None:
    conn.executemany(
        "INSERT INTO reviews (id, booking_id, provider_id, rating, comment, reviewed_at) VALUES (?,?,?,?,?,?)",
        [(r["review_id"], r["booking_id"], owner[r["booking_id"]]["provider_id"], int(float(r["rating"])),
          r["comment"].strip(), r["reviewed_at"]) for r in _read("reviews.csv") if r["booking_id"] in owner])


def _load_payments(conn, owner: dict[str, dict]) -> None:
    conn.executemany(
        "INSERT INTO past_payments (id, booking_id, customer_id, method, amount, paid_at, flagged) VALUES (?,?,?,?,?,?,?)",
        [(p["payment_id"], p["booking_id"], owner[p["booking_id"]]["customer_id"], p["method"].strip(),
          float(p["amount_pkr"]), p["paid_at"], int(p["is_flagged_fraud"] or 0))
         for p in _read("payments.csv") if p["booking_id"] in owner])


def _load_refund_checks(conn) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO refund_checks (booking_id, refund_eligible) VALUES (?,?)",
        [(r["booking_id"], 1 if str(r["refund_eligible"]).strip().lower() == "yes" else 0)
         for r in _read_xlsx("bookings_lookup.xlsx")])


def _load_support_requests(conn) -> None:
    by_email = {c["email"].strip().lower(): c["customer_id"] for c in _read("customers.csv")}
    rows_ = []
    for i, r in enumerate(_read_xlsx("customer_requests.xlsx"), start=1):
        cid = by_email.get(str(r["Email"]).strip().lower())
        if not cid:
            continue                                     # a ticket we cannot tie to a customer is skipped, not guessed
        rows_.append((f"SR-{i:03d}", cid, str(r["Booking ID"]).strip(), str(r["Subject"]).strip(),
                      str(r["Message"]).strip(), str(r["Date"])[:10]))
    conn.executemany("INSERT INTO support_requests (id, customer_id, booking_id, subject, message, request_date)"
                     " VALUES (?,?,?,?,?,?)", rows_)


def seed_if_empty() -> None:
    bookings = _read("bookings.csv")
    owner = {b["booking_id"]: b for b in bookings}
    with get_conn() as conn:
        if _count(conn, "customers") == 0:
            _load_catalogue(conn, bookings)
        if _count(conn, "past_bookings") == 0:
            _load_history(conn, bookings)
        if _count(conn, "reviews") == 0:
            _load_reviews(conn, owner)
        if _count(conn, "past_payments") == 0:
            _load_payments(conn, owner)
        if _count(conn, "refund_checks") == 0:
            _load_refund_checks(conn)
        if _count(conn, "support_requests") == 0:
            _load_support_requests(conn)

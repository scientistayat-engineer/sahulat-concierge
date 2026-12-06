"""Read-only analytics over the Data Pack tables. Feeds the dashboard / insights tab."""
from backend.app.core.db import get_conn, one, rows


def overview() -> dict:
    with get_conn() as conn:
        totals = {
            "customers": one(conn, "SELECT COUNT(*) AS n FROM customers")["n"],
            "providers": one(conn, "SELECT COUNT(*) AS n FROM providers")["n"],
            "bookings": one(conn, "SELECT COUNT(*) AS n FROM past_bookings")["n"],
            "payments": one(conn, "SELECT COUNT(*) AS n FROM past_payments")["n"],
            "reviews": one(conn, "SELECT COUNT(*) AS n FROM reviews")["n"],
            "avg_review": round(one(conn, "SELECT AVG(rating) AS a FROM reviews")["a"] or 0, 2),
        }
        monthly = rows(conn, "SELECT substr(booked_at,1,7) AS month, COUNT(*) AS bookings FROM past_bookings "
                             "GROUP BY month ORDER BY month")
        status = rows(conn, "SELECT status, COUNT(*) AS n FROM past_bookings GROUP BY status ORDER BY n DESC")
        channel = rows(conn, "SELECT channel, COUNT(*) AS n FROM past_bookings GROUP BY channel ORDER BY n DESC")
        by_category = rows(conn, "SELECT s.category, COUNT(*) AS bookings, ROUND(AVG(pb.quoted_price)) AS avg_price_pkr "
                                 "FROM past_bookings pb JOIN services s ON s.id = pb.service_id "
                                 "GROUP BY s.category ORDER BY bookings DESC")
        top_areas = rows(conn, "SELECT area, COUNT(*) AS bookings FROM past_bookings GROUP BY area ORDER BY bookings DESC LIMIT 6")
        pay_methods = rows(conn, "SELECT method, COUNT(*) AS payments, ROUND(SUM(amount)) AS total_pkr, "
                                 "SUM(flagged) AS flagged FROM past_payments GROUP BY method ORDER BY payments DESC")
        fraud = one(conn, "SELECT SUM(flagged) AS flagged, COUNT(*) AS total FROM past_payments")
        service_quality = rows(conn, "SELECT s.name AS service, COUNT(*) AS reviews, ROUND(AVG(r.rating),2) AS avg_rating "
                                     "FROM reviews r JOIN providers p ON p.id = r.provider_id JOIN services s ON s.id = p.service_id "
                                     "GROUP BY s.id ORDER BY avg_rating DESC")
        no_show = rows(conn, "SELECT p.id AS provider_id, p.name, COUNT(*) AS jobs, "
                             "ROUND(100.0 * SUM(pb.status='No-show') / COUNT(*), 1) AS no_show_pct "
                             "FROM past_bookings pb JOIN providers p ON p.id = pb.provider_id "
                             "WHERE pb.status IN ('Completed','No-show') GROUP BY p.id HAVING jobs >= 20 "
                             "ORDER BY no_show_pct DESC LIMIT 5")
    return {
        "totals": totals, "bookings_by_month": monthly, "booking_status": status, "booking_channel": channel,
        "by_category": by_category, "top_areas": top_areas, "payment_methods": pay_methods,
        "payment_fraud": {"flagged": fraud["flagged"] or 0, "total": fraud["total"],
                          "rate_pct": round(100.0 * (fraud["flagged"] or 0) / max(fraud["total"], 1), 2)},
        "service_quality": service_quality, "highest_no_show_providers": no_show,
    }

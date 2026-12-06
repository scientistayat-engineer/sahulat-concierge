"""Provider quality signals computed from the Data Pack (reviews + past bookings).

trust_score = 0.5 * profile rating
            + 0.5 * Bayesian-smoothed review average
            - 1.5 * no-show rate

The smoothing pulls a provider with only a few reviews toward the platform average, so
one 5-star review cannot outrank a provider with 40 solid ones. The no-show penalty makes
a provider who often fails to turn up rank lower even if the people who did get served were happy.
"""
from backend.app.core.db import one, rows

PRIOR_WEIGHT = 5          # a provider needs ~5 reviews before their own average counts as much as the platform's
NO_SHOW_PENALTY = 1.5


def _in(ids: list[str]) -> str:
    return ",".join("?" * len(ids))


def provider_stats(conn, provider_ids: list[str]) -> dict[str, dict]:
    if not provider_ids:
        return {}
    prior = one(conn, "SELECT AVG(rating) AS m FROM reviews")["m"] or 3.5
    rev = {r["provider_id"]: r for r in rows(
        conn, f"SELECT provider_id, COUNT(*) AS n, AVG(rating) AS avg FROM reviews "
              f"WHERE provider_id IN ({_in(provider_ids)}) GROUP BY provider_id", tuple(provider_ids))}
    book = {r["provider_id"]: r for r in rows(
        conn, f"SELECT provider_id, SUM(status='Completed') AS done, SUM(status='No-show') AS no_show "
              f"FROM past_bookings WHERE provider_id IN ({_in(provider_ids)}) GROUP BY provider_id", tuple(provider_ids))}
    out = {}
    for pid in provider_ids:
        n = rev.get(pid, {}).get("n", 0)
        avg = rev.get(pid, {}).get("avg") or prior
        smoothed = (avg * n + prior * PRIOR_WEIGHT) / (n + PRIOR_WEIGHT)
        done = (book.get(pid) or {}).get("done") or 0
        ns = (book.get(pid) or {}).get("no_show") or 0
        no_show_rate = ns / (done + ns) if (done + ns) else 0.0
        out[pid] = {"review_count": n, "review_avg": round(avg, 2) if n else None,
                    "review_smoothed": round(smoothed, 3), "no_show_rate": round(no_show_rate, 3),
                    "completed_jobs": done}
    return out


def trust_score(profile_rating: float, stats: dict) -> float:
    return round(0.5 * profile_rating + 0.5 * stats["review_smoothed"] - NO_SHOW_PENALTY * stats["no_show_rate"], 3)

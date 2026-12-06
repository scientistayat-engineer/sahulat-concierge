"""Rough Karachi geography, used only to order coverage suggestions (nearest areas first).

The Data Pack has no coordinates, so this adjacency list is written by hand and is an
approximation. It never decides who may serve a booking; provider_areas from the pack does that.
"""
NEIGHBOURS = {
    "Gulshan-e-Iqbal": ["Gulistan-e-Johar", "FB Area", "North Nazimabad", "Nazimabad"],
    "Gulistan-e-Johar": ["Gulshan-e-Iqbal", "Malir", "FB Area"],
    "North Nazimabad": ["Nazimabad", "FB Area", "Gulshan-e-Iqbal"],
    "Nazimabad": ["North Nazimabad", "Lyari", "FB Area", "Saddar"],
    "FB Area": ["Gulshan-e-Iqbal", "North Nazimabad", "Nazimabad", "PECHS"],
    "Malir": ["Korangi", "Gulistan-e-Johar"],
    "Korangi": ["DHA", "Malir"],
    "DHA": ["Clifton", "Korangi", "PECHS"],
    "Clifton": ["DHA", "Saddar"],
    "Saddar": ["Clifton", "PECHS", "Lyari", "Nazimabad"],
    "PECHS": ["Saddar", "DHA", "FB Area"],
    "Lyari": ["Saddar", "Nazimabad"],
}


def order_by_nearness(origin: str, coverage: list[dict]) -> list[dict]:
    """Sort [{'area':..., 'providers':n}] so direct neighbours come first, then by provider count."""
    near = NEIGHBOURS.get(origin, [])
    return sorted(coverage, key=lambda c: (c["area"] not in near, -c["providers"], c["area"]))

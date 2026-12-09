"""Build the Firebase Hosting folder: copies frontend/index.html and points it at the deployed API.

Usage:  python scripts/build_firebase.py https://your-api.vercel.app
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = 'window.SAHULAT_API_URL="";'


def main() -> None:
    if len(sys.argv) != 2 or not sys.argv[1].startswith("https://"):
        sys.exit("Usage: python scripts/build_firebase.py https://your-api.vercel.app")
    api_url = sys.argv[1].rstrip("/")
    html = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    if MARKER not in html:
        sys.exit("Marker not found in frontend/index.html; was the file edited?")
    out = ROOT / "firebase" / "public"
    out.mkdir(parents=True, exist_ok=True)
    (out / "index.html").write_text(html.replace(MARKER, f'window.SAHULAT_API_URL="{api_url}";', 1), encoding="utf-8")
    print(f"Wrote {out / 'index.html'} (API: {api_url})")


if __name__ == "__main__":
    main()

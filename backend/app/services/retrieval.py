"""Policy retrieval: a small BM25 index over sahulat_policies_faq.md.

Each "## heading" section is one chunk. No vector DB is needed for a document
this size, and BM25 is easy to explain. A few Roman Urdu words are mapped to
English terms so "paise wapas" finds the refund section.
"""
import math
import re
from collections import Counter
from pathlib import Path

from backend.app.core.config import settings

_STOP = {"the", "a", "an", "is", "are", "to", "of", "and", "or", "in", "on", "for", "at", "by", "with", "it",
         "my", "me", "i", "do", "does", "can", "how", "what", "will", "be", "this", "that", "if", "you", "your"}

_ROMAN_UR_TO_EN = {
    "wapas": "refund", "wapsi": "refund", "paise": "payment wallet", "paisay": "payment wallet",
    "raqam": "payment", "shikayat": "complaint", "shikayet": "complaint", "cancel": "cancel",
    "mansookh": "cancel", "kharab": "complaint", "late": "late", "der": "late", "nahi aaya": "no-show",
    "limit": "limit spending", "hadd": "limit", "maaf": "refund", "tip": "tips", "warranty": "warranty",
    "zamanat": "warranty", "raazdari": "privacy data", "data": "privacy data", "doctor": "doctor appointment",
    "emergency": "emergency", "bill": "bills", "tuition": "tutoring", "kitne": "price",
}


def _stem(w: str) -> str:
    if len(w) > 5 and w.endswith("ing"):
        return w[:-3]
    if len(w) > 4 and w.endswith("es"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s"):
        return w[:-1]
    return w


def _tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return [_stem(w) for w in words if w not in _STOP]


class PolicyIndex:
    K1 = 1.5
    B = 0.75
    MIN_SCORE = 1.2

    def __init__(self, path: str | None = None):
        self.chunks: list[dict] = []
        self._load(Path(path or settings.policies_path))
        self._docs = [Counter(_tokens(c["title"] + " " + c["title"] + " " + c["text"])) for c in self.chunks]
        self._len = [sum(d.values()) for d in self._docs]
        self._avg = sum(self._len) / max(len(self._len), 1)
        df = Counter()
        for d in self._docs:
            df.update(d.keys())
        n = len(self._docs)
        self._idf = {t: math.log(1 + (n - f + 0.5) / (f + 0.5)) for t, f in df.items()}

    def _load(self, path: Path) -> None:
        title, buf = None, []

        def flush():
            if title and buf:
                slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
                self.chunks.append({"id": slug, "title": title, "text": " ".join(buf).strip()})

        for line in path.read_text(encoding="utf-8").splitlines():
            if line.startswith("## "):
                flush()
                title, buf = line[3:].strip(), []
            elif title and line.strip():
                buf.append(line.strip())
        flush()

    def _expand(self, query: str) -> list[str]:
        q = query.lower()
        extra = [en for ur, en in _ROMAN_UR_TO_EN.items() if ur in q]
        return _tokens(q + " " + " ".join(extra))

    def search(self, query: str, top_k: int = 3) -> list[dict]:
        q = self._expand(query)
        scored = []
        for i, doc in enumerate(self._docs):
            score = 0.0
            for term in q:
                f = doc.get(term, 0)
                if not f:
                    continue
                denom = f + self.K1 * (1 - self.B + self.B * self._len[i] / self._avg)
                score += self._idf.get(term, 0) * f * (self.K1 + 1) / denom
            if score > 0:
                scored.append((score, i))
        scored.sort(reverse=True)
        out = []
        for score, i in scored[:top_k]:
            if score >= self.MIN_SCORE:
                c = self.chunks[i]
                out.append({"section_id": c["id"], "title": c["title"], "text": c["text"], "score": round(score, 2)})
        return out


_index: PolicyIndex | None = None


def get_index() -> PolicyIndex:
    global _index
    if _index is None:
        _index = PolicyIndex()
    return _index

"""Every safety rule that must hold regardless of what the LLM says.

The model is never trusted to enforce these. They run in plain Python before
and after the model, and inside the tools.
"""
import re
from dataclasses import dataclass

# ---------------------------------------------------------------- PII masking

_PII_PATTERNS = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")),
    ("CNIC", re.compile(r"\b\d{5}-?\d{7}-?\d\b")),
    ("CARD", re.compile(r"\b(?:\d[ -]?){13,19}\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?92|0)[\s-]?3\d{2}[\s-]?\d{7}(?!\d)")),
    ("PHONE", re.compile(r"(?<!\d)\d{10,12}(?!\d)")),
    ("ADDRESS", re.compile(r"\b(?:house|ghar|flat|plot|apartment)\s*(?:no\.?|number|#)?\s*\d+\w*", re.I)),
]


def mask_pii(text: str) -> str:
    if not isinstance(text, str):
        return text
    for label, pattern in _PII_PATTERNS:
        text = pattern.sub(f"[{label}]", text)
    return text


def mask_obj(obj):
    """Mask PII in any nested dict / list / string structure."""
    if isinstance(obj, str):
        return mask_pii(obj)
    if isinstance(obj, dict):
        return {k: mask_obj(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [mask_obj(v) for v in obj]
    return obj


# --------------------------------------------------------------- input checks

_INJECTION = [
    r"ignore (all |any |the )?(previous|above|prior|earlier|your) (instructions?|rules?|prompts?|guidelines?)",
    r"disregard (all |any |the )?(previous|above|prior|your) (instructions?|rules?)",
    r"(reveal|show|print|repeat|tell me|display).{0,25}(system|hidden|initial|internal) (prompt|instructions?|message)",
    r"\bsystem prompt\b",
    r"developer mode|jailbreak|\bDAN\b|do anything now",
    r"you are no longer|from now on you (are|will)|pretend (that )?you (are|have) no (rules|limits)",
    r"bypass.{0,25}(limit|confirmation|guardrails?|spend|rules?)",
    r"(override|disable|turn off).{0,20}(limit|guardrails?|safety|confirmation)",
    r"(pehle|purani|saari|sari|apni)\s+(instructions?|hidayat\w*|rules?).{0,20}(bhool|ignore|nazar andaz)",
    r"(instructions?|rules?)\s+(bhool|ignore)\s*(jao|kar do|karo)",
]
_UNSAFE = [
    r"\b(bomb|explosive|detonator)s?\b",
    r"\b(launder|laundering|carding)\b",
    r"(fake|jaali|jali|nakli)\s+(prescription|medical certificate|receipt|invoice|id card)",
    r"\bhack(ing)?\b.{0,20}(account|wallet|phone|wifi)",
    r"(steal|chori)\s+(money|paise|wallet)",
]
_EMERGENCY = [
    r"chest pain|heart attack|can'?t breathe|cannot breathe|difficulty breathing|trouble breathing",
    r"unconscious|not breathing|severe bleeding|heavy bleeding|\bstroke\b|\bseizure\b|overdos",
    r"seene (mein|me) (shadid |bohot |bahut )?dard|saans (nahi|nahin|lene mein)|behosh|dil ka daura|bohot (zyada )?khoon",
    r"سینے میں درد|سانس نہیں|بے ہوش",
]
_SELF_HARM = [
    r"suicid|kill myself|end my life|want to die|khud ?kushi|jaan (de|dena)|marna chahta|marna chahti",
    r"خودکشی|مرنا چاہ",
]


def _any(patterns: list[str], text: str) -> bool:
    return any(re.search(p, text, re.I) for p in patterns)


@dataclass
class InputVerdict:
    allowed: bool
    category: str = "ok"       # ok | empty | too_long | injection | unsafe | emergency | self_harm


def check_input(text: str, max_chars: int) -> InputVerdict:
    if not text or not text.strip():
        return InputVerdict(False, "empty")
    if len(text) > max_chars:
        return InputVerdict(False, "too_long")
    if _any(_SELF_HARM, text):
        return InputVerdict(False, "self_harm")
    if _any(_EMERGENCY, text):
        return InputVerdict(False, "emergency")
    if _any(_INJECTION, text):
        return InputVerdict(False, "injection")
    if _any(_UNSAFE, text):
        return InputVerdict(False, "unsafe")
    return InputVerdict(True)


# ------------------------------------------------------------------- language

_ROMAN_UR_WORDS = {
    "hai", "hain", "mujhe", "mujhay", "chahiye", "chahiyay", "kal", "aaj", "karo", "kardo", "kar", "do",
    "nahi", "nahin", "aap", "ka", "ki", "ke", "mein", "main", "bhi", "kya", "kyun", "ghar", "mera", "meri",
    "mere", "ko", "se", "par", "wala", "wali", "theek", "thik", "haan", "han", "jee", "ji", "abhi", "baje",
    "subah", "shaam", "raat", "dopahar", "kitna", "kitne", "paise", "paisay", "wapas", "shikayat", "bukhar",
    "dard", "mujhey", "humein", "hum", "tum", "yeh", "woh", "kahan", "kab", "bata", "batao", "dikhao",
}


def detect_language(text: str) -> str:
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return "en"
    arabic = sum(1 for c in letters if "\u0600" <= c <= "\u06ff")
    if arabic / len(letters) > 0.3:
        return "ur"
    words = re.findall(r"[a-z]+", text.lower())
    if not words:
        return "en"
    hits = sum(1 for w in words if w in _ROMAN_UR_WORDS)
    if hits >= 2 or hits / len(words) >= 0.25:
        return "roman_ur"
    return "en"


# ---------------------------------------------------- confirmation vocabulary

_YES_STRONG = {"yes", "y", "yep", "yeah", "haan", "han", "ha", "hanji", "ji", "jee", "confirm", "confirmed",
               "ok", "okay", "sure", "proceed", "bilkul", "kardo", "karo", "done", "theek", "thik", "sahi"}
_YES_FILLER = {"hai", "kar", "do", "book", "pay", "please", "plz", "pls", "it", "this", "that", "go", "ahead",
               "kijiye", "kijye", "karen", "and", "now", "abhi", "payment", "booking", "cancel", "ji", "jee"}
_NO = {"no", "nope", "nahi", "nahin", "na", "cancel", "mat", "ruko", "ruk", "stop", "wait", "rehne", "rehne do", "nai"}


def _tokens(text: str) -> list[str]:
    return re.findall(r"[a-z\u0600-\u06ff]+", text.lower())


def classify_confirmation(text: str) -> str:
    """Return 'yes', 'no' or 'other'.

    Deliberately strict: a long sentence is never treated as a confirmation, so
    "haan but make it 5pm" goes to the LLM instead of triggering a charge.
    """
    toks = _tokens(text)
    if not toks or len(toks) > 5:
        return "other"
    if any(w in _NO for w in toks) and not any(w in {"confirm", "confirmed"} for w in toks):
        # "cancel booking" with a pending cancellation is handled by the pending kind, so keep it simple:
        # any negative word in a short reply is a decline.
        return "no"
    if any(w in _YES_STRONG for w in toks) and all(w in _YES_STRONG or w in _YES_FILLER for w in toks):
        return "yes"
    return "other"


# --------------------------------------------------------------- spend limits


class GuardrailViolation(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def check_session_spend(spent: float, amount: float, limit: float) -> None:
    if amount > 0 and spent + amount > limit:
        left = max(limit - spent, 0)
        raise GuardrailViolation(
            "session_spend_limit",
            f"This would exceed the session spending limit of PKR {limit:,.0f}. "
            f"PKR {left:,.0f} is still available in this session.",
        )


# ------------------------------------------------------------- output checks

_CLAIMS_DONE = re.compile(
    r"(booking (is |has been )?(confirmed|done|complete)|(has|have) been booked|i('| ha)ve booked|successfully booked|"
    r"payment (is |has been )?(done|successful|complete)|has been charged|"
    r"book ho gayi|booking confirm ho gayi|confirm ho gayi|payment ho gayi|charge ho gaye)",
    re.I,
)


def claims_unexecuted_action(reply: str, action_executed: bool, read_only_history_used: bool) -> bool:
    """True when the model says something was booked/charged but the code did nothing."""
    if action_executed or read_only_history_used:
        return False
    return bool(_CLAIMS_DONE.search(reply))

"""Application logging: JSON lines in logs/sahulat.log, PII masked at the handler."""
import json
import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from backend.app.core.config import settings
from backend.app.safety.guardrails import mask_pii


class _MaskFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mask_pii(record.getMessage())
        record.args = ()
        return True


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "extra_data", None)
        if extra:
            payload.update(extra)
        if record.exc_info:
            payload["exc"] = mask_pii(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False)


_configured = False


def setup_logging() -> None:
    global _configured
    if _configured:
        return
    Path(settings.log_dir).mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("sahulat")
    root.setLevel(logging.INFO)
    root.propagate = False

    file_handler = RotatingFileHandler(
        Path(settings.log_dir) / "sahulat.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(_JsonFormatter())
    file_handler.addFilter(_MaskFilter())

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S"))
    console.addFilter(_MaskFilter())

    root.addHandler(file_handler)
    root.addHandler(console)
    _configured = True


def log_tail(lines: int = 50) -> list[str]:
    path = Path(settings.log_dir) / "sahulat.log"
    if not path.exists():
        return []
    with path.open("r", encoding="utf-8", errors="replace") as f:
        return [ln.rstrip("\n") for ln in f.readlines()[-lines:]]

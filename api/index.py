"""Vercel entry point: exposes the FastAPI app and prepares storage without relying on lifespan events."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.app.agents.orchestrator import Concierge
from backend.app.core.db import init_db
from backend.app.core.logging_setup import setup_logging
from backend.app.main import app
from backend.app.services.seed import seed_if_empty

setup_logging()
init_db()
seed_if_empty()                       # loads the Data Pack into /tmp/sahulat.db on a cold start
app.state.concierge = Concierge()

"""Application entry point: builds the FastAPI app and wires startup."""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.app.agents.orchestrator import Concierge
from backend.app.api.routes import router
from backend.app.core.config import ROOT, settings
from backend.app.core.db import init_db
from backend.app.core.logging_setup import setup_logging
from backend.app.services.seed import seed_if_empty

log = logging.getLogger("sahulat.api")


@asynccontextmanager
async def lifespan(app: FastAPI):
    setup_logging()
    init_db()
    seed_if_empty()
    app.state.concierge = Concierge()
    log.info(f"Sahulat concierge started, model={settings.llm_model}, fallback={settings.llm_fallback_model or 'none'}, key_set={bool(settings.llm_api_key)}")
    yield


app = FastAPI(title="Sahulat Concierge API", version="1.1.0", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
app.include_router(router)


# The UI is plain HTML/CSS/JS in /frontend, served by the same process (no CORS or build step needed).
FRONTEND = ROOT / "frontend"
app.mount("/app", StaticFiles(directory=FRONTEND), name="frontend")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(FRONTEND / "index.html")

"""
MANibela API (FastAPI).

  GET    /api/health                  -> liveness check
  POST   /api/session                 -> start a session, returns {session_id, config}
  POST   /api/session/{id}/frame      -> body = one JPEG, returns the detection result
  DELETE /api/session/{id}            -> stop a session
  POST   /api/session/{id}/stop       -> same as DELETE (usable from sendBeacon)

Camera frames are processed in memory and never written to disk.
"""

import os
import secrets
import threading
import time
from pathlib import Path

from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles

from detector import FaceAnalyzer, SessionState, public_config
from image_utils import decode_jpeg


# ============================================================
# SETTINGS (override with environment variables)
# ============================================================

# Comma-separated list of allowed website origins, e.g.
#   ALLOWED_ORIGINS=https://manibela.netlify.app
# "*" allows any site (fine for local testing, tighten it when deployed).
ALLOWED_ORIGINS = [
    o.strip() for o in os.getenv("ALLOWED_ORIGINS", "*").split(",") if o.strip()
]

SESSION_TTL_SECONDS = float(os.getenv("SESSION_TTL_SECONDS", "60"))
MAX_SESSIONS = int(os.getenv("MAX_SESSIONS", "20"))
MAX_FRAME_BYTES = int(os.getenv("MAX_FRAME_BYTES", str(1_500_000)))


# ============================================================
# SESSION STORE
# ============================================================

class SessionStore:
    """In-memory sessions. Idle sessions expire automatically."""

    def __init__(self, ttl: float, max_sessions: int):
        self.ttl = ttl
        self.max_sessions = max_sessions
        self._sessions: dict[str, SessionState] = {}
        self._lock = threading.Lock()

    def _purge_expired(self, now: float):
        expired = [
            sid for sid, s in self._sessions.items() if now - s.last_seen > self.ttl
        ]
        for sid in expired:
            del self._sessions[sid]

    def create(self) -> str:
        now = time.time()
        with self._lock:
            self._purge_expired(now)
            if len(self._sessions) >= self.max_sessions:
                raise HTTPException(503, "Server is busy. Please try again shortly.")
            sid = secrets.token_urlsafe(16)
            self._sessions[sid] = SessionState(last_seen=now)
            return sid

    def get(self, sid: str) -> SessionState | None:
        now = time.time()
        with self._lock:
            self._purge_expired(now)
            state = self._sessions.get(sid)
            if state is not None:
                state.last_seen = now
            return state

    def remove(self, sid: str) -> bool:
        with self._lock:
            return self._sessions.pop(sid, None) is not None

    def count(self) -> int:
        with self._lock:
            return len(self._sessions)


store = SessionStore(SESSION_TTL_SECONDS, MAX_SESSIONS)
analyzer = FaceAnalyzer()


# ============================================================
# APP
# ============================================================

@asynccontextmanager
async def lifespan(_app):
    yield
    analyzer.close()


app = FastAPI(
    title="MANibela API",
    docs_url="/api/docs",
    openapi_url="/api/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=ALLOWED_ORIGINS,
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type"],
)

NO_STORE = {"Cache-Control": "no-store"}


@app.get("/api/health")
def health():
    return JSONResponse({"status": "ok", "sessions": store.count()}, headers=NO_STORE)


@app.post("/api/session")
def start_session():
    sid = store.create()
    return JSONResponse(
        {"session_id": sid, "config": public_config()}, headers=NO_STORE
    )


def _process(state: SessionState, data: bytes) -> dict:
    frame = decode_jpeg(data)
    if frame is None:
        raise HTTPException(400, "Could not read the image. Send a JPEG frame.")
    with state.lock:  # one frame at a time per session
        return analyzer.process(frame, state)


@app.post("/api/session/{session_id}/frame")
async def receive_frame(session_id: str, request: Request):
    state = store.get(session_id)
    if state is None:
        raise HTTPException(404, "Session not found or expired.")

    data = await request.body()

    if not data:
        raise HTTPException(400, "Empty frame.")
    if len(data) > MAX_FRAME_BYTES:
        raise HTTPException(413, "Frame is too large.")

    result = await run_in_threadpool(_process, state, data)
    return JSONResponse(result, headers=NO_STORE)


@app.delete("/api/session/{session_id}")
@app.post("/api/session/{session_id}/stop")
def stop_session(session_id: str):
    store.remove(session_id)
    return JSONResponse({"stopped": True}, headers=NO_STORE)


# ============================================================
# OPTIONAL: serve the website from the same server (local testing)
# ============================================================

_frontend = Path(__file__).resolve().parent.parent / "frontend"

if _frontend.is_dir():
    app.mount("/", StaticFiles(directory=_frontend, html=True), name="frontend")

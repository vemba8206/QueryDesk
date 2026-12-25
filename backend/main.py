from uuid import uuid4
from contextlib import asynccontextmanager
from threading import Event, Thread
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from config import settings
from routes.documents import router as documents_router
from routes.conversations import router as conversations_router
from routes.chat import router as chat_router
from database import admin
from services.ingestion import run_worker

@asynccontextmanager
async def lifespan(_app: FastAPI):
    stop = Event()
    worker = None
    if not settings.missing():
        worker = Thread(target=run_worker, args=(stop,), daemon=True, name='querydesk-ingestion')
        worker.start()
    yield
    stop.set()
    if worker: worker.join(timeout=5)

app = FastAPI(title=settings.app_name, lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=[s.strip() for s in settings.cors_origins.split(",")], allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"], allow_headers=["Authorization", "Content-Type"])
app.include_router(documents_router, prefix="/api/v1")
app.include_router(conversations_router, prefix="/api/v1")
app.include_router(chat_router, prefix="/api/v1")

@app.middleware("http")
async def request_id(request: Request, call_next):
    identifier = request.headers.get("x-request-id", str(uuid4()))[:100]
    response = await call_next(request)
    response.headers["X-Request-ID"] = identifier
    return response

@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}

@app.get("/ready")
def ready():
    missing = settings.missing()
    if missing:
        return JSONResponse({"status": "not_ready", "missing": missing}, status_code=503)
    try:
        admin().table('documents').select('id').limit(1).execute()
    except Exception:
        return JSONResponse({"status": "not_ready", "dependency": "supabase"}, status_code=503)
    return {"status": "ready"}

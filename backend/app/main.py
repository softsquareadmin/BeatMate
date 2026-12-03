import logging

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from backend.app.api import configurations, knowledge, platform, sessions, visits
from backend.app.core.database import engine
from backend.app.core.errors import AppError
from backend.app.core.settings import get_settings

log = logging.getLogger("beatmate.api")
app = FastAPI(
    title="BeatMate", version="1.0.0", description="Trusted internal field-sales conversation intelligence"
)


@app.exception_handler(AppError)
async def app_error(request, error):
    return JSONResponse({"detail": error.message, "code": error.code}, status_code=error.status_code)


@app.exception_handler(SQLAlchemyError)
async def database_error(request, error):
    log.error("Database operation failed (%s)", type(error).__name__)
    return JSONResponse(
        {
            "detail": "Database unavailable or schema not initialized. Check DATABASE_URL and run the SQL setup scripts.",
            "code": "database_error",
        },
        status_code=503,
    )


@app.exception_handler(ValidationError)
async def validation_error(request, error):
    # Pydantic input objects can contain sensitive transcript text; return only messages.
    return JSONResponse(
        {"detail": [{"loc": e["loc"], "msg": e["msg"]} for e in error.errors()]}, status_code=422
    )


@app.middleware("http")
async def protect_uploads(request: Request, call_next):
    length = request.headers.get("content-length")
    if request.method == "POST" and request.url.path == "/api/sessions" and length is None:
        return JSONResponse({"detail": "Recording uploads require a Content-Length header"}, status_code=411)
    limit = get_settings().max_upload_size_mb * 1024 * 1024 + 1024 * 1024
    if length and (not length.isdigit() or int(length) > limit):
        return JSONResponse({"detail": "Request exceeds the application upload limit"}, status_code=413)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = "no-store"
    return response


@app.get("/health")
def health():
    return {"status": "ok", "service": "BeatMate API"}


@app.get("/health/ready")
def ready():
    with engine().connect() as connection:
        connection.execute(
            text("SELECT id FROM organizations WHERE id = :id"), {"id": get_settings().active_organization_id}
        ).one()
    return {"status": "ready"}


for router in (configurations.router, knowledge.router, platform.router, sessions.router, visits.router):
    app.include_router(router, prefix="/api")

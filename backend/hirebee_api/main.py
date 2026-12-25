"""Private, invite-only candidate API. The public GitHub Pages site stays separate."""
from pathlib import Path
import re

from fastapi import Depends, FastAPI, File, HTTPException, Query, Request, Response, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles

from .ai import AIUnavailable, InvalidAIOutput, OpenAIAssistant
from .config import Settings
from .db import PostgresRepository, QuotaExceeded, token_digest
from .documents import DocumentError, MAX_UPLOAD, extract_document
from .schemas import AIRequest, ProfileInput

TOKEN = re.compile(r"hb_[A-Za-z0-9_-]{43}\Z")
STATIC = Path(__file__).parent / "static"


def create_app(settings=None, repo=None, assistant=None):
    settings = settings or Settings.from_env()
    repo = repo if repo is not None else PostgresRepository(settings)
    assistant = assistant if assistant is not None else OpenAIAssistant(settings)
    app = FastAPI(title="HireBee Candidate API", version="0.2.0",
                  description="Invite-only private candidate workspace. No automatic job applications.")
    bearer = HTTPBearer(auto_error=False)

    def account(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
        if credentials and TOKEN.fullmatch(credentials.credentials):
            account_id = repo.account_for_token(token_digest(credentials.credentials))
            if account_id:
                return account_id
        raise HTTPException(401, "A valid candidate token is required", headers={"WWW-Authenticate": "Bearer"})

    @app.middleware("http")
    async def privacy_headers(request: Request, call_next):
        length = request.headers.get("content-length")
        if length and (not length.isdecimal() or int(length) > 3 * 1024 * 1024):
            response = JSONResponse({"detail": "Request exceeds the size limit"}, status_code=413)
        else:
            response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path not in ("/docs", "/redoc", "/docs/oauth2-redirect"):
            response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
        return response

    @app.exception_handler(RequestValidationError)
    async def validation_error(_request, _exc):
        # FastAPI's default errors include input values, which may contain CV text.
        return JSONResponse({"detail": "Invalid request fields or missing explicit consent"}, status_code=422)

    @app.get("/healthz")
    def health():
        return {"status": "ok"}

    @app.get("/readyz")
    def readiness():
        try:
            if repo.ready():
                return {"status": "ready", "ai_configured": assistant.enabled}
        except Exception:
            pass
        raise HTTPException(503, "Database not ready")

    @app.get("/", include_in_schema=False)
    def workspace():
        return FileResponse(STATIC / "index.html")

    app.mount("/workspace-static", StaticFiles(directory=STATIC), name="workspace-static")

    @app.get("/v1/jobs")
    def list_jobs(q: str = Query("", max_length=100), field: str = Query("", max_length=100),
                  source: str = Query("", max_length=100), limit: int = Query(30, ge=1, le=100),
                  offset: int = Query(0, ge=0, le=5000), _account: str = Depends(account)):
        return repo.list_jobs(q, field, source, limit, offset)

    @app.get("/v1/jobs/{job_id}")
    def get_job(job_id: str, _account: str = Depends(account)):
        job = repo.get_job(job_id)
        if not job:
            raise HTTPException(404, "Listing unavailable or expired")
        return job

    @app.get("/v1/me/profile")
    def get_profile(account_id: str = Depends(account)):
        return {"facts": repo.get_profile(account_id)}

    @app.put("/v1/me/profile")
    def put_profile(profile: ProfileInput, account_id: str = Depends(account)):
        facts = [{"id": f"F{i:02d}", "text": fact}
                 for i, fact in enumerate(dict.fromkeys(profile.facts), 1)]
        repo.put_profile(account_id, facts)
        return {"facts": facts}

    @app.delete("/v1/me/profile", status_code=204)
    def delete_profile(account_id: str = Depends(account)):
        repo.delete_profile(account_id)
        return Response(status_code=204)

    @app.delete("/v1/me", status_code=204)
    def delete_account(account_id: str = Depends(account)):
        repo.delete_account(account_id)
        return Response(status_code=204)

    @app.post("/v1/cv/extract")
    def extract_cv(file: UploadFile = File(...), _account: str = Depends(account)):
        try:
            return extract_document(file.filename, file.file.read(MAX_UPLOAD + 1))
        except DocumentError as exc:
            raise HTTPException(400, str(exc)) from exc
        finally:
            file.file.close()

    def make_draft(mode, payload, account_id):
        if not assistant.enabled:
            raise HTTPException(503, "AI is not configured")
        facts = repo.get_profile(account_id)
        if not facts:
            raise HTTPException(409, "Save your reviewed candidate facts first")
        job = repo.get_job(payload.job_id)
        if not job:
            raise HTTPException(404, "Listing unavailable or expired")
        try:
            remaining = repo.reserve_ai_attempt(account_id)
        except QuotaExceeded as exc:
            raise HTTPException(429, "Daily AI attempt limit reached (UTC)") from exc
        try:
            result = assistant.draft(mode, job, facts, payload.job_description)
        except (AIUnavailable, InvalidAIOutput) as exc:
            raise HTTPException(502, "AI draft unavailable; an attempt was counted. Please retry later.") from exc
        return {"model": settings.openai_model, "draft": result, "remaining_today": remaining,
                "review_required": True, "listing_eligibility": job.get("eligibility", "unverified")}

    @app.post("/v1/ai/match")
    def match(payload: AIRequest, account_id: str = Depends(account)):
        return make_draft("match", payload, account_id)

    @app.post("/v1/ai/tailor")
    def tailor(payload: AIRequest, account_id: str = Depends(account)):
        return make_draft("tailor", payload, account_id)

    return app


app = create_app()

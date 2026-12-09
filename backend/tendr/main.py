import logging
from typing import Annotated

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import APIRouter, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, SQLAlchemyError
from starlette.concurrency import run_in_threadpool

from tendr import events, media, office, reports, security
from tendr.contracts import (
    Amendment,
    Attachment,
    Claim,
    Complete,
    DisposeMedia,
    Flag,
    FollowUp,
    Login,
    Outreach,
    PartRequest,
    Password,
    Patient,
    Report,
    Review,
    Session,
    SignedUrl,
    Submission,
    Upload,
    UploadProgress,
    UploadRequest,
)
from tendr.db import engine
from tendr.security import COOKIE, Clinical, Provider, SignedIn, Triager

app = FastAPI(title="Tendr", docs_url=None, redoc_url=None, openapi_url="/api/openapi.json")
api = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)


@app.middleware("http")
async def no_cache(request: Request, call_next):
    response = await call_next(request)
    response.headers["Cache-Control"] = "no-store"
    return response


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, error: RequestValidationError):
    return JSONResponse({"detail": "Invalid request fields"}, status_code=422)


@app.exception_handler(ClientError)
@app.exception_handler(BotoCoreError)
async def storage_error(request: Request, error: Exception):
    logger.warning("Storage operation failed: %s", type(error).__name__)
    return JSONResponse({"detail": "Storage temporarily unavailable"}, status_code=503)


@app.exception_handler(SQLAlchemyError)
async def database_error(request: Request, error: SQLAlchemyError):
    state = getattr(error.orig, "sqlstate", None) if isinstance(error, DBAPIError) else None
    logger.error("Database operation failed: %s (%s)", type(error).__name__, state)
    return JSONResponse({"detail": "Database operation failed"}, status_code=503)


@api.get("/health")
def health() -> dict[str, str]:
    try:
        with engine().connect() as db:
            db.execute(text("SELECT 1"))
    except SQLAlchemyError:
        raise HTTPException(503, "Database unavailable") from None
    return {"status": "ok"}


@api.post("/auth/login")
def login(body: Login, request: Request, response: Response) -> Session:
    return security.login(body, request, response)


@api.get("/auth/session")
def session(identity: SignedIn) -> Session:
    return identity[1].public()


@api.post("/auth/password")
def password(body: Password, response: Response, identity: SignedIn) -> Session:
    return security.change_password(*identity, body, response)


@api.post("/auth/logout", status_code=204)
def logout(request: Request, response: Response, identity: SignedIn) -> None:
    security.logout(*identity, request, response)


@api.get("/patients")
def patient_list(identity: Provider) -> list[Patient]:
    return reports.patient_list(*identity)


@api.get("/reports")
def report_list(
    identity: Provider,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[Report]:
    return reports.list_reports(*identity, offset=offset, limit=limit)


@api.post("/reports")
def submit_report(body: Submission, identity: Provider) -> Report:
    return reports.submit(*identity, body)


@api.get("/reports/{report_id}")
def report_detail(report_id: str, identity: Provider) -> Report:
    return reports.get_report(*identity, report_id, read=True)


@api.get("/reports/{report_id}/versions")
def report_versions(report_id: str, identity: Provider) -> list[Report]:
    return reports.list_versions(*identity, report_id)


@api.post("/reports/{report_id}/amend")
def amend_report(report_id: str, body: Amendment, identity: Provider) -> Report:
    return reports.amend(*identity, report_id, body)


@api.post("/uploads")
def create_upload(body: UploadRequest, identity: Provider) -> Upload:
    return media.create_upload(*identity, body)


@api.get("/uploads/{upload_id}")
def upload_progress(upload_id: str, identity: Provider) -> UploadProgress:
    return media.progress(*identity, upload_id)


@api.post("/uploads/{upload_id}/parts")
def sign_part(upload_id: str, body: PartRequest, identity: Provider) -> SignedUrl:
    return media.sign(*identity, upload_id, body.partNumber)


@api.post("/uploads/{upload_id}/complete")
def complete_upload(upload_id: str, body: Complete, identity: Provider) -> Attachment:
    return media.complete_upload(*identity, upload_id)


@api.get("/attachments/{attachment_id}/playback")
def playback(attachment_id: str, identity: Clinical) -> SignedUrl:
    return media.playback(*identity, attachment_id)


@api.get("/triage")
def triage_list(
    identity: Triager,
    offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[Report]:
    return reports.list_reports(*identity, offset=offset, limit=limit)


@api.get("/triage/{report_id}")
def triage_detail(report_id: str, identity: Triager) -> Report:
    return reports.get_report(*identity, report_id, read=True)


@api.get("/triage/{report_id}/versions")
def triage_versions(report_id: str, identity: Triager) -> list[Report]:
    return reports.list_versions(*identity, report_id)


@api.post("/triage/{report_id}/claim")
def claim_case(report_id: str, body: Claim, identity: Triager) -> Report:
    return reports.claim(*identity, report_id, body)


@api.post("/triage/{report_id}/review")
def review(report_id: str, body: Review, identity: Triager) -> Report:
    return reports.act(*identity, report_id, body)


@api.post("/triage/{report_id}/flag")
def flag(report_id: str, body: Flag, identity: Triager) -> Report:
    return reports.act(*identity, report_id, body)


@api.post("/triage/{report_id}/follow-up")
def follow_up(report_id: str, body: FollowUp, identity: Triager) -> Report:
    return reports.act(*identity, report_id, body)


@api.post("/triage/{report_id}/outreach")
def outreach(report_id: str, body: Outreach, identity: Triager) -> Report:
    return reports.act(*identity, report_id, body)


@api.post("/triage/{report_id}/dispose-media")
def dispose(report_id: str, body: DisposeMedia, identity: Triager) -> Report:
    return reports.act(*identity, report_id, body)


@api.get("/events")
async def event_stream(request: Request) -> StreamingResponse:
    token = request.cookies.get(COOKIE)
    actor = await run_in_threadpool(events.current_actor, token)
    return StreamingResponse(
        events.stream(token, actor),
        media_type="text/event-stream",
        headers={"X-Accel-Buffering": "no"},
    )


app.include_router(api)
app.include_router(office.router)

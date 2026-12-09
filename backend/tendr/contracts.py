from datetime import datetime
from typing import Annotated, Literal

from fastapi import Body
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from tendr.media_formats import MAX_BYTES

Identifier = Annotated[str, StringConstraints(min_length=1, max_length=128)]
Note = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=10_000)]
Role = Literal["provider", "triager"]


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Login(Contract):
    username: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    password: Annotated[str, StringConstraints(min_length=1, max_length=256)]


class Password(Contract):
    password: Annotated[str, StringConstraints(min_length=12, max_length=256)]
    currentPassword: Annotated[str, StringConstraints(min_length=1, max_length=256)] | None = None


class User(Contract):
    id: str
    role: Role
    username: str


class Session(Contract):
    user: User
    setupRequired: bool
    csrfToken: str


class Patient(Contract):
    id: str
    name: str


class Vitals(Contract):
    pulse: Annotated[int, Field(ge=1, le=350)]
    bloodPressure: Annotated[
        str, StringConstraints(strip_whitespace=True, pattern=r"^\d{1,3}/\d{1,3}$")
    ]


def distinct_attachments(attachment_ids: list[str]) -> list[str]:
    if len(set(attachment_ids)) != len(attachment_ids):
        raise ValueError("Duplicate attachment")
    return attachment_ids


AttachmentIds = Annotated[
    list[Identifier], Field(max_length=20), AfterValidator(distinct_attachments)
]


class Submission(Contract):
    idempotencyKey: Identifier
    patientId: Identifier
    observations: Note
    vitals: Vitals
    attachmentIds: AttachmentIds


class Amendment(Contract):
    baseVersion: Annotated[int, Field(ge=1)]
    idempotencyKey: Identifier
    observations: Note
    vitals: Vitals
    attachmentIds: AttachmentIds


class Claim(Contract):
    assigneeId: Identifier | None
    expectedAssigneeId: Identifier | None


class Attachment(Contract):
    id: str
    filename: str
    status: Literal["pending", "ready", "failed", "abandoned"]
    kind: Literal["image", "video"]
    dispositionReason: str | None = None


class HistoryEntry(Contract):
    kind: str
    actor: str
    occurredAt: datetime
    outcome: str | None


class Report(Contract):
    id: str
    version: int
    patientId: str
    patientName: str
    submittedAt: datetime
    updatedAt: datetime
    observations: str
    vitals: Vitals
    attachments: list[Attachment]
    reviewedVersion: int | None
    reviewedAttachmentIds: list[str]
    flagReason: str | None
    lastOutreach: str | None
    followUpOutcome: str | None
    assigneeId: str | None
    assigneeUsername: str | None
    history: list[HistoryEntry]


class UploadRequest(Contract):
    patientId: Identifier
    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    contentType: str
    size: Annotated[int, Field(ge=1, le=MAX_BYTES)]


class Upload(Contract):
    id: str
    partSize: int


class CompletedPart(Contract):
    partNumber: int
    etag: str


class UploadProgress(Upload):
    completedParts: list[CompletedPart]


class PartRequest(Contract):
    partNumber: Annotated[int, Field(ge=1, le=10_000)]


Complete = Annotated[dict[str, object], Body(max_length=0)]


class SignedUrl(Contract):
    url: str


class Review(Contract):
    version: Annotated[int, Field(ge=1)]
    readyAttachmentIds: list[Identifier] = Field(max_length=20)


class Flag(Contract):
    reason: Note


class FollowUp(Contract):
    outcome: Note
    version: Annotated[int, Field(ge=1)] | None = None


class Outreach(Contract):
    outcome: Note


class DisposeMedia(Contract):
    attachmentId: Identifier
    reason: Note

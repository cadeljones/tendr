from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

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


class Submission(Contract):
    idempotencyKey: Identifier
    patientId: Identifier
    observations: Note
    vitals: Vitals
    attachmentIds: list[Identifier] = Field(max_length=20)

    @model_validator(mode="after")
    def distinct_attachments(self):
        if len(set(self.attachmentIds)) != len(self.attachmentIds):
            raise ValueError("Duplicate attachment")
        return self


class Attachment(Contract):
    id: str
    filename: str
    status: Literal["pending", "ready", "failed", "abandoned"]


class Report(Contract):
    id: str
    version: int
    patientName: str
    observations: str
    vitals: Vitals
    attachments: list[Attachment]
    reviewedVersion: int | None
    reviewedAttachmentIds: list[str]
    flagReason: str | None
    lastOutreach: str | None
    followUpOutcome: str | None


class UploadRequest(Contract):
    patientId: Identifier
    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    contentType: Literal["video/mp4"]
    size: Annotated[int, Field(ge=1, le=64 * 1024 * 1024)]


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


class Complete(Contract):
    pass


class SignedUrl(Contract):
    url: str


class Review(Contract):
    version: Annotated[int, Field(ge=1)]
    readyAttachmentIds: list[Identifier] = Field(max_length=20)


class Flag(Contract):
    reason: Note


class FollowUp(Contract):
    outcome: Note


class Outreach(Contract):
    outcome: Note


class DisposeMedia(Contract):
    attachmentId: Identifier
    reason: Note

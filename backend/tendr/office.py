"""Same-office onboarding. Docs: docs/decisions/0001-access.md."""

from typing import Annotated

from fastapi import APIRouter, HTTPException
from pydantic import StringConstraints, field_validator
from sqlalchemy import text
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import DBAPIError

from tendr.contracts import Contract, Identifier, Role, User
from tendr.security import PASSWORDS, Triager, new_temporary_password

router = APIRouter(prefix="/api/office")


class NewStaff(Contract):
    username: Annotated[
        str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9._-]{0,99}$", strip_whitespace=True)
    ]
    role: Role

    @field_validator("username", mode="before")
    @classmethod
    def normalize_username(cls, value: object) -> object:
        return value.lower() if isinstance(value, str) else value


class Staff(User):
    active: bool


class Handoff(Contract):
    temporaryPassword: str


class IssuedStaff(Staff, Handoff):
    pass


class NewPatient(Contract):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Assignments(Contract):
    providerIds: list[Identifier]


class OfficePatient(Assignments):
    id: str
    name: str


def query(db: Connection, statement: str, **parameters: object) -> list[RowMapping]:
    try:
        return list(db.execute(text(statement), parameters).mappings())
    except DBAPIError as error:
        match getattr(error.orig, "sqlstate", None):
            case "PT403":
                raise HTTPException(403, "Access denied") from None
            case "PT404":
                raise HTTPException(404, "Office resource not found") from None
            case "PT409":
                raise HTTPException(
                    409, "Keep another active office staff member with access"
                ) from None
            case "PT422":
                raise HTTPException(422, "Invalid office fields") from None
            case "23505":
                raise HTTPException(409, "Username unavailable") from None
            case "55P03":
                raise HTTPException(409, "Account busy; retry the request") from None
        raise


@router.get("/staff")
def list_staff(identity: Triager) -> list[Staff]:
    return [
        Staff.model_validate(row)
        for row in query(identity[0], "SELECT * FROM public.office_staff()")
    ]


@router.post("/staff")
def create_staff(body: NewStaff, identity: Triager) -> IssuedStaff:
    secret = new_temporary_password()
    [row] = query(
        identity[0],
        "SELECT * FROM public.office_create_staff(:username, :role, :credential)",
        username=body.username,
        role=body.role,
        credential=PASSWORDS.hash(secret),
    )
    return IssuedStaff.model_validate(dict(row, temporaryPassword=secret))


@router.post("/staff/{id}/reset")
def reset_staff(id: Identifier, identity: Triager) -> Handoff:
    secret = new_temporary_password()
    query(
        identity[0],
        "SELECT public.office_change_staff(:target, :credential)",
        target=id,
        credential=PASSWORDS.hash(secret),
    )
    return Handoff(temporaryPassword=secret)


@router.post("/staff/{id}/revoke", status_code=204)
def revoke_staff(id: Identifier, identity: Triager) -> None:
    query(identity[0], "SELECT public.office_change_staff(:target, NULL)", target=id)


@router.get("/patients")
def list_patients(identity: Triager) -> list[OfficePatient]:
    return [
        OfficePatient.model_validate(row)
        for row in query(identity[0], "SELECT * FROM public.office_patients(NULL)")
    ]


@router.post("/patients")
def create_patient(body: NewPatient, identity: Triager) -> OfficePatient:
    [row] = query(identity[0], "SELECT * FROM public.office_create_patient(:name)", name=body.name)
    return OfficePatient.model_validate(row)


@router.post("/patients/{id}/assignments")
def replace_assignments(id: Identifier, body: Assignments, identity: Triager) -> OfficePatient:
    [row] = query(
        identity[0],
        "SELECT * FROM public.office_assign_patient(:target, CAST(:providers AS text[]))",
        target=id,
        providers=body.providerIds,
    )
    return OfficePatient.model_validate(row)

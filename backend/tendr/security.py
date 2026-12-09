"""Opaque sessions and transaction identity. Docs: docs/decisions/0001-access.md."""

import os
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from hashlib import sha256
from ipaddress import IPv6Address, ip_address
from secrets import choice, compare_digest, token_urlsafe
from socket import SOCK_STREAM, getaddrinfo
from typing import Annotated

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, insert, select, text, update
from sqlalchemy.engine import Connection

from tendr.contracts import Login, Password, Role, Session, User
from tendr.db import demo_mode, engine, local_mode, lock
from tendr.schema import audit, login_limits, sessions, users

COOKIE = os.environ.get("TENDR_SESSION_COOKIE", "tendr_session")
PASSWORDS = PasswordHasher()
SESSION_TTL = timedelta(hours=12)
SETUP_TTL = timedelta(minutes=15)
LOGIN_WINDOW = timedelta(minutes=5)
LOGIN_IP_LIMIT = 30
LOGIN_USERNAME_LIMIT = 15
LOGIN_SHARD_CAPACITY = 64


def secure_cookie() -> bool:
    return not local_mode() or os.environ.get("TENDR_PUBLIC_HTTPS") == "true"


def new_temporary_password() -> str:
    alphabet = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
    return "".join(choice(alphabet) for _ in range(8))


def digest(value: str) -> str:
    return sha256(value.encode()).hexdigest()


@cache
def dummy_hash() -> str:
    return PASSWORDS.hash(token_urlsafe(32))


@dataclass(frozen=True)
class Actor:
    id: str
    username: str
    role: Role
    office_id: str
    setup: bool = False
    csrf: str = ""

    def public(self) -> Session:
        return Session(
            user=User(id=self.id, role=self.role, username=self.username),
            setupRequired=self.setup,
            csrfToken=self.csrf,
        )


def audit_action(
    db: Connection, actor: str, office: str | None, target: str, action: str, outcome: str = "ok"
) -> None:
    db.execute(
        insert(audit)
        .inline()
        .values(actor=actor, office_id=office, target=target, action=action, outcome=outcome)
    )


def scope(db: Connection, actor: Actor) -> None:
    db.execute(
        text("""
        SELECT set_config('tendr.user_id', :user, true),
               set_config('tendr.office_id', :office, true),
               set_config('tendr.role', :role, true)
    """),
        {
            "user": actor.id,
            "office": actor.office_id,
            "role": "setup" if actor.setup else actor.role,
        },
    )


def authenticate(db: Connection, token: str | None, *, protect: bool = False) -> Actor:
    if not token or len(token) > 128:
        raise HTTPException(401, "Authentication required")
    row = (
        db.execute(
            text("SELECT * FROM public.session_actor(:token, :protect)"),
            {"token": digest(token), "protect": protect},
        )
        .mappings()
        .one_or_none()
    )
    if not row or (row.demo and not demo_mode()):
        raise HTTPException(401, "Session expired or revoked")
    actor = Actor(row.user_id, row.username, row.role, row.office_id, row.setup, row.csrf)
    scope(db, actor)
    return actor


def authorize(request: Request, actor: Actor, roles: tuple[Role, ...], *, setup=False) -> None:
    if request.method != "GET" and not compare_digest(
        actor.csrf.encode(), request.headers.get("X-CSRF-Token", "").encode()
    ):
        raise HTTPException(403, "Invalid CSRF token")
    if actor.role not in roles or (actor.setup and not setup):
        raise HTTPException(403, "Access denied")


def request_scope(*roles: Role, setup=False):
    def dependency(request: Request):
        actor = None
        try:
            with engine().begin() as db:
                actor = authenticate(
                    db, request.cookies.get(COOKIE), protect=request.method != "GET"
                )
                authorize(request, actor, roles, setup=setup)
                yield db, actor
        except HTTPException as error:
            if actor is not None and error.status_code in {403, 404}:
                target = next(iter(request.path_params.values()), "")
                route = request.scope.get("route")
                with engine().begin() as db:
                    audit_action(
                        db,
                        actor.id,
                        actor.office_id,
                        digest(str(target)) if target else "endpoint",
                        getattr(route, "name", "access"),
                        "denied",
                    )
            raise

    return Depends(dependency, scope="function")


SignedIn = Annotated[tuple[Connection, Actor], request_scope("provider", "triager", setup=True)]
Provider = Annotated[tuple[Connection, Actor], request_scope("provider")]
Triager = Annotated[tuple[Connection, Actor], request_scope("triager")]
Clinical = Annotated[tuple[Connection, Actor], request_scope("provider", "triager")]


def new_session(db: Connection, actor: Actor, response: Response) -> Session:
    token, csrf = token_urlsafe(32), token_urlsafe(32)
    ttl = SETUP_TTL if actor.setup else SESSION_TTL
    db.execute(
        insert(sessions).values(
            token_hash=digest(token),
            user_id=actor.id,
            office_id=actor.office_id,
            role=actor.role,
            csrf=csrf,
            setup=actor.setup,
            expires_at=datetime.now(UTC) + ttl,
        )
    )
    response.set_cookie(
        COOKIE,
        token,
        max_age=int(ttl.total_seconds()),
        httponly=True,
        secure=secure_cookie(),
        samesite="strict",
        path="/api",
    )
    return Actor(actor.id, actor.username, actor.role, actor.office_id, actor.setup, csrf).public()


def canonical_ip(value: str) -> str:
    address = ip_address(value)
    if isinstance(address, IPv6Address):
        return str(address.ipv4_mapped or IPv6Address(int(address)))
    return str(address)


def login_address(request: Request) -> str:
    peer = request.client.host if request.client else "unknown"
    proxy = os.environ.get("TENDR_LOGIN_PROXY")
    forwarded = request.headers.getlist("X-Tendr-Client-IP")
    try:
        peer = canonical_ip(peer)
        if proxy and len(forwarded) == 1:
            client = canonical_ip(forwarded[0])
            proxy_ips = {
                canonical_ip(str(info[4][0])) for info in getaddrinfo(proxy, 0, type=SOCK_STREAM)
            }
            if proxy_ips == {peer}:
                return client
    except OSError, ValueError:
        pass
    return peer


def rate_key(dimension: str, identifier: str) -> str:
    hashed = digest(identifier)
    return f"signin:{dimension}:{hashed[:2]}:{hashed}"


def take_login_attempt(db: Connection, key: str, limit: int) -> bool:
    shard = key.rsplit(":", 1)[0] + ":"
    lock(db, shard)
    now = datetime.now(UTC)
    rows = db.execute(
        select(login_limits).where(
            login_limits.c.rate_key >= shard, login_limits.c.rate_key < shard + "g"
        )
    ).all()
    existing = next((row for row in rows if row.rate_key == key), None)
    if existing and existing.window_start > now - LOGIN_WINDOW:
        if existing.attempts >= limit:
            return False
        db.execute(
            update(login_limits)
            .where(login_limits.c.rate_key == key)
            .values(attempts=existing.attempts + 1)
        )
        return True

    values = {"rate_key": key, "attempts": 1, "window_start": now}
    reusable = existing or next(
        (row for row in rows if row.window_start <= now - LOGIN_WINDOW), None
    )
    if reusable:
        db.execute(
            update(login_limits)
            .where(login_limits.c.rate_key == reusable.rate_key)
            .values(**values)
        )
    elif len(rows) < LOGIN_SHARD_CAPACITY:
        db.execute(insert(login_limits).values(**values))
    else:
        return False
    return True


def throttle_login(username: str, address: str) -> None:
    with engine().begin() as db:
        allowed = take_login_attempt(db, rate_key("ip", address), LOGIN_IP_LIMIT) and (
            take_login_attempt(db, rate_key("username", username), LOGIN_USERNAME_LIMIT)
        )
    if not allowed:
        raise HTTPException(429, "Too many sign-in attempts", headers={"Retry-After": "300"})


def login_account(db: Connection, username: str):
    return (
        db.execute(text("SELECT * FROM public.login_account(:username)"), {"username": username})
        .mappings()
        .one_or_none()
    )


def verify_password(credential: str, password: str) -> bool:
    try:
        return PASSWORDS.verify(credential, password)
    except VerificationError, InvalidHashError:
        return False


def login(data: Login, request: Request, response: Response) -> Session:
    username = data.username.lower()
    throttle_login(username, login_address(request))
    result = None
    with engine().begin() as db:
        row = login_account(db, username)
        credential = (row.password_hash if row else None) or dummy_hash()
        valid = (
            verify_password(credential, data.password)
            and row
            and row.password_hash
            and (not row.demo or demo_mode())
            and (row.temporary_until is None or row.temporary_until > datetime.now(UTC))
        )
        if row and valid:
            actor = Actor(
                row.id, row.username, row.role, row.office_id, row.temporary_until is not None
            )
            scope(db, actor)
            if actor.setup:
                db.execute(
                    update(users)
                    .where(users.c.id == actor.id)
                    .values(
                        password_hash=None,
                        temporary_until=None,
                    )
                )
            result = new_session(db, actor, response)
            audit_action(db, actor.id, actor.office_id, actor.id, "login")
        else:
            audit_action(
                db,
                row.id if row else "anonymous",
                row.office_id if row else None,
                row.id if row else "account",
                "login",
                "denied",
            )
    if result is None:
        raise HTTPException(401, "Invalid credentials")
    return result


def change_password(db: Connection, actor: Actor, data: Password, response: Response) -> Session:
    if not actor.setup:
        if data.currentPassword is None:
            raise HTTPException(400, "Current password is required")
        row = login_account(db, actor.username)
        if (
            not row
            or not row.password_hash
            or not verify_password(row.password_hash, data.currentPassword)
        ):
            raise HTTPException(403, "Invalid current password")
    db.execute(
        update(users)
        .where(users.c.id == actor.id)
        .values(
            password_hash=PASSWORDS.hash(data.password),
            temporary_until=None,
        )
    )
    db.execute(delete(sessions).where(sessions.c.user_id == actor.id))
    audit_action(db, actor.id, actor.office_id, actor.id, "password-changed")
    active = Actor(actor.id, actor.username, actor.role, actor.office_id)
    scope(db, active)
    return new_session(db, active, response)


def logout(db: Connection, actor: Actor, request: Request, response: Response) -> None:
    db.execute(delete(sessions).where(sessions.c.token_hash == digest(request.cookies[COOKIE])))
    audit_action(db, actor.id, actor.office_id, actor.id, "logout")
    response.delete_cookie(
        COOKIE, path="/api", secure=secure_cookie(), httponly=True, samesite="strict"
    )

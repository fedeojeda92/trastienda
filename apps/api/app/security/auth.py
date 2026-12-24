"""Panel users: password hashing (Argon2) and the signed session cookie.

The session stores only user and tenant ids; the user is re-loaded from the database
on every request through a tenant session, so RLS also applies to authentication.
"""

import uuid
from typing import Annotated, Literal

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select

from app.db.models import User
from app.db.session import system_session, tenant_session
from app.tenants.service import TenantContext, get_tenant

_hasher = PasswordHasher()
# Verifying against this when the email does not exist keeps response times equal,
# so the login cannot be used to discover which emails have an account.
_DUMMY_HASH = _hasher.hash("not-a-real-password")

Role = Literal["admin", "operator"]


def hash_password(password: str) -> str:
    return _hasher.hash(password)


async def authenticate(email: str, password: str) -> User | None:
    async with system_session() as s:  # login is cross-tenant by nature: email -> tenant
        user = await s.scalar(select(User).where(User.email == email.lower().strip()))
    try:
        _hasher.verify(user.password_hash if user else _DUMMY_HASH, password)
    except VerifyMismatchError:
        return None
    return user


class CurrentUser:
    def __init__(self, user: User, tenant: TenantContext) -> None:
        self.user = user
        self.tenant = tenant


async def current_user(request: Request) -> CurrentUser:
    raw_user, raw_tenant = request.session.get("user_id"), request.session.get("tenant_id")
    if not raw_user or not raw_tenant:
        raise HTTPException(status_code=401, detail="Inicia sesión")
    tenant = await get_tenant(uuid.UUID(raw_tenant))
    if tenant is None:
        raise HTTPException(status_code=401, detail="Inicia sesión")
    async with tenant_session(tenant.id) as s:
        user = await s.get(User, uuid.UUID(raw_user))
    if user is None:
        request.session.clear()
        raise HTTPException(status_code=401, detail="Inicia sesión")
    return CurrentUser(user, tenant)


CurrentUserDep = Annotated[CurrentUser, Depends(current_user)]


def require_role(*roles: Role):  # type: ignore[no-untyped-def]
    async def check(cu: CurrentUserDep) -> CurrentUser:
        if cu.user.role not in roles:
            raise HTTPException(status_code=403, detail="No tienes permiso para esto")
        return cu

    return Depends(check)

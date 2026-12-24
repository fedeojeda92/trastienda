"""Loading tenants and checking their channel keys."""

import hashlib
import hmac
import uuid
from dataclasses import dataclass

from sqlalchemy import select

from app.db.models import Tenant
from app.db.session import system_session
from app.tenants.config import TenantConfig


@dataclass(frozen=True)
class TenantContext:
    id: uuid.UUID
    slug: str
    name: str
    config: TenantConfig
    channel_key_hash: str

    def accepts_channel_key(self, key: str | None) -> bool:
        return key is not None and hmac.compare_digest(hash_key(key), self.channel_key_hash)


def hash_key(key: str) -> str:
    """Channel keys are long random strings, so a plain SHA-256 is enough (no salt/KDF)."""
    return hashlib.sha256(key.encode()).hexdigest()


def to_context(row: Tenant) -> TenantContext:
    return TenantContext(
        id=row.id,
        slug=row.slug,
        name=row.name,
        config=TenantConfig.model_validate(row.config),
        channel_key_hash=row.channel_key_hash,
    )


async def get_tenant_by_slug(slug: str) -> TenantContext | None:
    async with system_session() as session:
        row = await session.scalar(select(Tenant).where(Tenant.slug == slug))
    return to_context(row) if row else None


async def get_tenant(tenant_id: uuid.UUID) -> TenantContext | None:
    async with system_session() as session:
        row = await session.get(Tenant, tenant_id)
    return to_context(row) if row else None

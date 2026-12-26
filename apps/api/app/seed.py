"""Demo data: two companies with different rules, and their staff.

    uv run python -m app.seed

Idempotent: re-running updates the config instead of duplicating tenants.
Channel keys and the demo password come from the environment, never from code.
"""

import asyncio
import os
import uuid
from decimal import Decimal

from sqlalchemy import select

from app.db.models import Tenant, User
from app.db.session import system_session
from app.security.auth import hash_password
from app.tenants.config import ErpConnection, OrderRules, TenantConfig
from app.tenants.service import hash_key

TENANTS = [
    {
        "slug": "suministros-bahia",
        "name": "Suministros Bahía",
        "config": TenantConfig(
            agents=["orders"],
            business_description=(
                "almacén de materiales de construcción en Cádiz: cemento, áridos, ladrillo, "
                "pladur, cerámica y saneamiento, para empresas de reformas y particulares"
            ),
            tone="cercano, de tú, como en el mostrador de un almacén de barrio; frases cortas",
            erp=ErpConnection(
                mcp_url="{ERP_BASE_URL}/suministros-bahia/mcp",
                token_env="ERP_TOKEN_SUMINISTROS_BAHIA",
            ),
            orders=OrderRules(
                auto_confirm_max_eur=Decimal("300"),
                walk_in_customer_id="C-0000",
            ),
        ),
        "key_env": "DEMO_CHANNEL_KEY_SUMINISTROS_BAHIA",
        "users": [
            ("admin@suministrosbahia.example", "Administración", "admin"),
            ("mostrador@suministrosbahia.example", "Mostrador", "operator"),
        ],
    },
    {
        "slug": "climasur",
        "name": "ClimaSur Instalaciones",
        "config": TenantConfig(
            agents=["orders"],
            business_description=(
                "instaladora de aire acondicionado y aerotermia en Cádiz y Jerez: venta, "
                "instalación, mantenimiento y reparaciones"
            ),
            tone="profesional y tranquilizador, de usted",
            escalation_contact="Técnico de guardia: +34 611 000 999",
            erp=ErpConnection(
                mcp_url="{ERP_BASE_URL}/climasur/mcp", token_env="ERP_TOKEN_CLIMASUR"
            ),
            # ClimaSur wants to review every quote before it is confirmed.
            orders=OrderRules(auto_confirm_max_eur=None, walk_in_customer_id="CS-000"),
        ),
        "key_env": "DEMO_CHANNEL_KEY_CLIMASUR",
        "users": [("admin@climasur.example", "Administración", "admin")],
    },
]


async def seed() -> None:
    password = os.environ.get("DEMO_PASSWORD")
    if not password:
        raise SystemExit("Set DEMO_PASSWORD (see .env.example)")
    async with system_session() as s:
        for spec in TENANTS:
            key = os.environ.get(str(spec["key_env"]))
            if not key:
                raise SystemExit(f"Set {spec['key_env']} (see .env.example)")
            config = spec["config"]
            assert isinstance(config, TenantConfig)
            tenant = await s.scalar(select(Tenant).where(Tenant.slug == spec["slug"]))
            if tenant is None:
                tenant = Tenant(id=uuid.uuid4(), slug=str(spec["slug"]))
                s.add(tenant)
            tenant.name = str(spec["name"])
            tenant.config = config.model_dump(mode="json")
            tenant.channel_key_hash = hash_key(key)
            await s.flush()

            for email, name, role in spec["users"]:  # type: ignore[attr-defined]
                user = await s.scalar(select(User).where(User.email == email))
                if user is None:
                    user = User(id=uuid.uuid4(), tenant_id=tenant.id, email=email)
                    s.add(user)
                user.name, user.role = name, role
                user.password_hash = hash_password(password)
            print(f"✔ {tenant.name} ({tenant.slug})")


if __name__ == "__main__":
    asyncio.run(seed())

"""Per-tenant configuration: what makes the same platform behave differently per company.

Stored as JSONB on the tenant row and validated with Pydantic on every load, so a
bad config fails loudly at the boundary instead of deep inside an agent.
"""

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

AgentName = Literal["orders", "support", "collections"]


class ErpConnection(BaseModel):
    """How to reach the company's ERP. The token itself never lives in the database:
    only the name of the environment variable (or secret) that holds it."""

    # May contain {ERP_BASE_URL}, filled in from settings at runtime, so the same
    # tenant config works locally, in Docker and in production.
    mcp_url: str
    token_env: str


class WhatsAppConnection(BaseModel):
    """WhatsApp Cloud API for this company. Secrets are referenced by env var name."""

    phone_number_id: str
    token_env: str  # access token to send messages
    app_secret_env: str  # signs the webhooks Meta sends us
    verify_token_env: str  # the token we gave Meta when registering the webhook


class OrderRules(BaseModel):
    # Orders up to this amount (EUR, before VAT) are confirmed without a human.
    # None means every order goes to the approval queue.
    auto_confirm_max_eur: Decimal | None = None
    # Below this catalogue match score, a line is treated as ambiguous.
    min_match_score: float = Field(default=0.45, ge=0, le=1)
    require_approval_for_unknown_customers: bool = True
    max_lines: int = 30
    # ERP account used when the customer is not registered ("clientes de contado").
    walk_in_customer_id: str | None = None


class TenantConfig(BaseModel):
    agents: list[AgentName] = Field(default_factory=lambda: list[AgentName](["orders"]))
    business_description: str
    tone: str = "cercano y profesional, de usted, frases cortas"
    vat_rate: Decimal = Decimal("0.21")
    escalation_contact: str | None = None
    erp: ErpConnection
    orders: OrderRules = Field(default_factory=OrderRules)
    whatsapp: WhatsAppConnection | None = None

    def has_agent(self, agent: AgentName) -> bool:
        return agent in self.agents

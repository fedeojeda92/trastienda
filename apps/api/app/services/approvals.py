"""Human-in-the-loop: a person approves or rejects what the agent prepared.

Approving executes the ERP write with idempotency key `approval:<id>`. Combined with
the row lock, a double click, two operators at once or a retry after a timeout all
end in exactly one order in the customer's ERP.
"""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select

from app.agents.orders.reply import fmt_eur
from app.db.models import Approval, AuditEvent, ChatMessage, User
from app.db.session import tenant_session
from app.erp.port import ErpError, OrderLineIn
from app.services.platform import Platform
from app.tenants.service import TenantContext


class ApprovalError(Exception):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


async def approve(
    platform: Platform, tenant: TenantContext, approval_id: uuid.UUID, user: User
) -> Approval:
    async with tenant_session(tenant.id) as s:
        approval = await s.scalar(
            select(Approval).where(Approval.id == approval_id).with_for_update()
        )
        if approval is None:
            raise ApprovalError("Aprobación no encontrada", 404)
        if approval.status != "pending":
            raise ApprovalError(f"Ya está en estado «{approval.status}»", 409)

        payload = approval.payload
        if not payload.get("customer_id"):
            raise ApprovalError("El pedido no tiene cliente asignado en el ERP", 422)

        lines = [
            OrderLineIn(
                sku=ln["sku"],
                quantity=Decimal(ln["quantity"]),
                unit_price_eur=Decimal(ln["unit_price_eur"]),
            )
            for ln in payload["lines"]
        ]
        delivery = payload.get("delivery_date")
        try:
            async with platform.erp(tenant.config) as erp:
                created = await erp.create_order(
                    customer_id=payload["customer_id"],
                    lines=lines,
                    idempotency_key=f"approval:{approval.id}",
                    delivery_date=datetime.fromisoformat(delivery).date() if delivery else None,
                    notes=payload.get("notes"),
                )
        except ErpError as exc:
            # Stays pending so it can be retried; the failure is recorded.
            s.add(
                AuditEvent(
                    id=uuid.uuid4(),
                    tenant_id=tenant.id,
                    actor=f"user:{user.email}",
                    action="approval.erp_failed",
                    detail={"approval_id": str(approval.id), "error": str(exc)},
                )
            )
            raise ApprovalError(f"El ERP rechazó el pedido: {exc}", 502) from exc

        order = created.order
        approval.status = "approved"
        approval.decided_by = user.id
        approval.decided_at = _now()
        approval.result = {"erp_order_id": order.id, "total_eur": str(order.total_eur)}
        s.add(
            ChatMessage(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                conversation_id=approval.conversation_id,
                sender="staff",
                body=(
                    f"Su pedido {order.id} queda confirmado por {fmt_eur(order.total_eur)} "
                    "(sin IVA). ¡Gracias!"
                ),
            )
        )
        s.add(
            AuditEvent(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                actor=f"user:{user.email}",
                action="approval.approved",
                detail={"approval_id": str(approval.id), "erp_order_id": order.id},
            )
        )
        return approval


async def reject(
    tenant: TenantContext, approval_id: uuid.UUID, user: User, reason: str
) -> Approval:
    async with tenant_session(tenant.id) as s:
        approval = await s.scalar(
            select(Approval).where(Approval.id == approval_id).with_for_update()
        )
        if approval is None:
            raise ApprovalError("Aprobación no encontrada", 404)
        if approval.status != "pending":
            raise ApprovalError(f"Ya está en estado «{approval.status}»", 409)
        approval.status = "rejected"
        approval.decided_by = user.id
        approval.decided_at = _now()
        approval.result = {"reason": reason}
        s.add(
            ChatMessage(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                conversation_id=approval.conversation_id,
                sender="staff",
                body=f"No podemos confirmar su pedido tal cual: {reason}. Le llamamos para verlo.",
            )
        )
        s.add(
            AuditEvent(
                id=uuid.uuid4(),
                tenant_id=tenant.id,
                actor=f"user:{user.email}",
                action="approval.rejected",
                detail={"approval_id": str(approval.id), "reason": reason},
            )
        )
        return approval

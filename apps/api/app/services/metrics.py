"""Pilot KPIs: the numbers a business owner uses to decide whether this pays off.

"Measure before deciding": every run stores its outcome, cost and latency, so these
are plain SQL over our own tables, independent of the tracing vendor.
"""

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from pydantic import BaseModel
from sqlalchemy import Numeric, cast, func, select

from app.db.models import AgentRun, Approval, ChatMessage, Conversation
from app.db.session import tenant_session

# Outcomes where no person had to step in.
AUTONOMOUS = {"confirmed", "quote_sent", "needs_clarification", "not_an_order"}


class Metrics(BaseModel):
    days: int
    conversations: int
    customer_messages: int
    runs: int
    outcomes: dict[str, int]
    resolved_without_human_pct: float
    orders_auto_confirmed: int
    orders_approved: int
    approvals_pending: int
    approvals_rejected: int
    median_approval_minutes: float | None
    order_value_eur: Decimal
    avg_latency_ms: float
    p95_latency_ms: float
    total_cost_usd: Decimal
    avg_cost_per_run_usd: Decimal
    total_tokens: int


async def compute_metrics(tenant_id: uuid.UUID, days: int = 30) -> Metrics:
    since = datetime.now(UTC).replace(tzinfo=None) - timedelta(days=days)
    async with tenant_session(tenant_id) as s:
        conversations = await s.scalar(
            select(func.count()).select_from(Conversation).where(Conversation.created_at >= since)
        )
        customer_messages = await s.scalar(
            select(func.count())
            .select_from(ChatMessage)
            .where(ChatMessage.sender == "customer", ChatMessage.created_at >= since)
        )
        outcome_rows = await s.execute(
            select(AgentRun.outcome, func.count())
            .where(AgentRun.created_at >= since)
            .group_by(AgentRun.outcome)
        )
        outcomes: dict[str, int] = {o: n for o, n in outcome_rows}
        agg = (
            await s.execute(
                select(
                    func.coalesce(func.avg(AgentRun.latency_ms), 0),
                    func.coalesce(func.percentile_cont(0.95).within_group(AgentRun.latency_ms), 0),
                    func.coalesce(func.sum(AgentRun.cost_usd), 0),
                    func.coalesce(func.sum(AgentRun.input_tokens + AgentRun.output_tokens), 0),
                ).where(AgentRun.created_at >= since)
            )
        ).one()
        auto_value = await s.scalar(
            select(
                func.coalesce(
                    func.sum(cast(AgentRun.detail["erp_order"]["total_eur"].as_string(), Numeric)),
                    0,
                )
            ).where(AgentRun.outcome == "confirmed", AgentRun.created_at >= since)
        )
        approval_rows = await s.execute(
            select(Approval.status, func.count())
            .where(Approval.created_at >= since)
            .group_by(Approval.status)
        )
        approvals: dict[str, int] = {st: n for st, n in approval_rows}
        approved_value = await s.scalar(
            select(
                func.coalesce(func.sum(cast(Approval.result["total_eur"].as_string(), Numeric)), 0)
            ).where(Approval.status == "approved", Approval.created_at >= since)
        )
        median_wait = await s.scalar(
            select(
                func.percentile_cont(0.5).within_group(
                    func.extract("epoch", Approval.decided_at - Approval.created_at) / 60
                )
            ).where(Approval.decided_at.is_not(None), Approval.created_at >= since)
        )

    runs = sum(outcomes.values())
    autonomous = sum(n for o, n in outcomes.items() if o in AUTONOMOUS)
    total_cost = Decimal(str(agg[2]))
    return Metrics(
        days=days,
        conversations=conversations or 0,
        customer_messages=customer_messages or 0,
        runs=runs,
        outcomes=outcomes,
        resolved_without_human_pct=round(100 * autonomous / runs, 1) if runs else 0.0,
        orders_auto_confirmed=outcomes.get("confirmed", 0),
        orders_approved=approvals.get("approved", 0),
        approvals_pending=approvals.get("pending", 0),
        approvals_rejected=approvals.get("rejected", 0),
        median_approval_minutes=round(float(median_wait), 1) if median_wait is not None else None,
        order_value_eur=Decimal(str(auto_value or 0)) + Decimal(str(approved_value or 0)),
        avg_latency_ms=round(float(agg[0]), 1),
        p95_latency_ms=round(float(agg[1]), 1),
        total_cost_usd=total_cost,
        avg_cost_per_run_usd=(total_cost / runs).quantize(Decimal("0.000001"))
        if runs
        else Decimal(0),
        total_tokens=int(agg[3]),
    )

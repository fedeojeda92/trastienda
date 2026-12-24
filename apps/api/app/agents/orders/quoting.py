"""Steps 2-3: match each line against the ERP catalogue and price it. No LLM here.

Matching uses the ERP's own search (via MCP); prices come from the ERP's price
engine (customer discount included); totals are computed with Decimal. The LLM
never produces a number the customer pays.
"""

from decimal import ROUND_HALF_UP, Decimal

from app.agents.orders.schemas import ExtractedLine, Quote, QuoteLine
from app.erp.port import ErpPort

CENT = Decimal("0.01")
# If the runner-up scores this close to the best match, we cannot tell them apart.
AMBIGUITY_MARGIN = 0.04


def _money(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


async def match_lines(
    erp: ErpPort, lines: list[ExtractedLine], *, min_score: float
) -> list[QuoteLine]:
    result: list[QuoteLine] = []
    for line in lines:
        matches = await erp.search_products(line.search_query, limit=3)
        best = matches[0] if matches else None
        if best is None or best.score < min_score:
            result.append(
                QuoteLine(
                    description=line.description,
                    quantity=line.quantity,
                    status="not_found",
                    match_score=best.score if best else 0.0,
                    alternatives=matches,
                )
            )
            continue
        runner_up = matches[1] if len(matches) > 1 else None
        ambiguous = runner_up is not None and best.score - runner_up.score < AMBIGUITY_MARGIN
        result.append(
            QuoteLine(
                description=line.description,
                quantity=line.quantity,
                status="ambiguous" if ambiguous else "ok",
                sku=None if ambiguous else best.sku,
                product_name=None if ambiguous else best.name,
                unit=best.unit,
                match_score=best.score,
                alternatives=matches if ambiguous else [],
            )
        )
    return result


async def price_lines(
    erp: ErpPort, lines: list[QuoteLine], *, customer_id: str | None, vat_rate: Decimal
) -> Quote:
    skus = sorted({ln.sku for ln in lines if ln.sku})
    prices = {p.sku: p for p in await erp.get_prices(skus, customer_id)} if skus else {}

    priced: list[QuoteLine] = []
    for line in lines:
        price = prices.get(line.sku) if line.sku else None
        if price is None:
            priced.append(line)
            continue
        status = line.status
        if price.stock <= 0:
            status = "no_stock"
        elif price.stock < line.quantity:
            status = "partial_stock"
        priced.append(
            line.model_copy(
                update={
                    "status": status,
                    "product_name": price.name,
                    "unit": price.unit,
                    "unit_price_eur": price.unit_price_eur,
                    "line_total_eur": _money(price.unit_price_eur * line.quantity),
                    "stock": price.stock,
                }
            )
        )

    subtotal = _money(sum((ln.line_total_eur or Decimal(0) for ln in priced), Decimal(0)))
    vat = _money(subtotal * vat_rate)
    return Quote(
        lines=priced,
        subtotal_eur=subtotal,
        vat_rate=vat_rate,
        vat_eur=vat,
        total_eur=subtotal + vat,
    )

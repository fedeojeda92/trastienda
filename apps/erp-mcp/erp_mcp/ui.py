"""A read-only screen of the simulated ERP, for demos: what the SME's own software shows.

It plays the client's management program (which in real life has its own UI, e.g. SAP
or A3), so it looks deliberately different from Trastienda. It reads the same in-memory
store the MCP tools use, so an order created by the agent appears here at once, and
the stock goes down. Local use only: it is not exposed through the demo tunnel.
"""

from datetime import date
from decimal import Decimal
from html import escape

from erp_mcp.store import ErpStore

STYLE = """
body{margin:0;font:14px/1.4 Tahoma,Verdana,sans-serif;background:#d9dee5;color:#1b2430}
header{background:#2b4a6f;color:#fff;padding:10px 18px;display:flex;gap:18px;align-items:baseline}
header b{font-size:17px} header small{opacity:.8}
nav{background:#3d6290;padding:4px 18px} nav a{color:#fff;margin-right:14px;text-decoration:none}
nav a.on{font-weight:bold;text-decoration:underline}
main{padding:14px 18px;display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(460px,1fr))}
section{background:#fff;border:1px solid #9aa7b6}
h2{margin:0;padding:6px 10px;background:#e8ecf1;border-bottom:1px solid #9aa7b6;font-size:13px;text-transform:uppercase}
table{width:100%;border-collapse:collapse;font-size:13px}
th,td{padding:4px 8px;border-bottom:1px solid #e1e5ea;text-align:left;vertical-align:top}
th{background:#f4f6f8;font-weight:bold}
td.n{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tr.new td{background:#fff6cf}
.tag{display:inline-block;padding:0 6px;border:1px solid #2b4a6f;color:#2b4a6f;font-size:11px}
.low{color:#b3261e;font-weight:bold}
.foot{padding:6px 10px;color:#5b6775;font-size:12px}
"""


def _eur(value: Decimal) -> str:
    whole, _, cents = f"{value:,.2f}".partition(".")
    return f"{whole.replace(',', '.')},{cents} €"


def _qty(value: Decimal) -> str:
    return f"{value.normalize():f}"


def render(slug: str, stores: dict[str, ErpStore]) -> str:
    store = stores[slug]
    data = store.data
    names = {c.id: c.name for c in data.customers}
    products = {p.sku: p for p in data.products}
    today = date.today()

    nav = "".join(
        f'<a href="/ui/{s}" class="{"on" if s == slug else ""}">{escape(st.data.company)}</a>'
        for s, st in stores.items()
    )

    order_rows = []
    for o in sorted(data.orders, key=lambda o: o.id, reverse=True):
        lines = (
            "<br>".join(
                f"{_qty(ln.quantity)} × {escape(products[ln.sku].name if ln.sku in products else ln.sku)}"
                f" a {_eur(ln.unit_price_eur)}"
                for ln in o.lines
            )
            or "<i>—</i>"
        )
        notes = f"<br><i>{escape(o.notes)}</i>" if o.notes else ""
        delivery = f"<br>entrega {o.delivery_date:%d/%m/%Y}" if o.delivery_date else ""
        from_agent = o.source == "mcp"
        origin = '<span class="tag">vía Trastienda (MCP)</span>' if from_agent else "ERP"
        order_rows.append(
            f'<tr class="{"new" if from_agent else ""}">'
            f"<td><b>{escape(o.id)}</b><br>{o.created_at:%d/%m/%Y}</td>"
            f"<td>{escape(names.get(o.customer_id, o.customer_id))}</td>"
            f"<td>{lines}{notes}</td>"
            f"<td>{escape(o.status)}{delivery}</td>"
            f'<td class="n">{_eur(o.total_eur)}</td><td>{origin}</td></tr>'
        )

    product_rows = "".join(
        f"<tr><td>{escape(p.sku)}</td><td>{escape(p.name)}</td>"
        f'<td class="n">{_eur(p.price_eur)}</td>'
        f'<td class="n {"low" if p.stock < 10 else ""}">{p.stock} {escape(p.unit)}</td></tr>'
        for p in data.products
    )
    customer_rows = "".join(
        f"<tr><td>{escape(c.id)}</td><td>{escape(c.name)}</td><td>{escape(c.phone or '—')}</td>"
        f'<td class="n">{_qty(c.discount_pct)} %</td><td class="n">{c.payment_terms_days} días</td></tr>'
        for c in data.customers
    )
    invoice_rows = "".join(
        f"<tr><td>{escape(i.id)}</td><td>{escape(names.get(i.customer_id, i.customer_id))}</td>"
        f'<td class="n">{_eur(i.amount_eur)}</td>'
        f'<td class="{"low" if not i.paid and i.due < today else ""}">{i.due:%d/%m/%Y}'
        f"{' · vencida' if not i.paid and i.due < today else ''}</td>"
        f"<td>{'Pagada' if i.paid else 'Pendiente'}</td></tr>"
        for i in data.invoices
    )

    return f"""<!doctype html><html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="5">
<title>Gestión · {escape(data.company)}</title><style>{STYLE}</style></head><body>
<header><b>GestiónPyme 2009</b><small>Programa de gestión simulado · {escape(data.company)}</small></header>
<nav>{nav}</nav>
<main>
<section style="grid-column:1/-1"><h2>Pedidos ({len(data.orders)})</h2>
<table><tr><th>Pedido</th><th>Cliente</th><th>Líneas</th><th>Estado / entrega</th><th class="n">Total s/IVA</th><th>Origen</th></tr>
{"".join(order_rows)}</table>
<div class="foot">Se actualiza cada 5 segundos. En amarillo, los pedidos que creó el agente de Trastienda por MCP.</div></section>
<section><h2>Artículos y stock</h2><table><tr><th>Código</th><th>Artículo</th><th class="n">Tarifa</th><th class="n">Stock</th></tr>{product_rows}</table></section>
<section><h2>Clientes</h2><table><tr><th>Código</th><th>Nombre</th><th>Teléfono</th><th class="n">Dto.</th><th class="n">Pago</th></tr>{customer_rows}</table>
<h2>Facturas</h2><table><tr><th>Factura</th><th>Cliente</th><th class="n">Importe</th><th>Vence</th><th>Estado</th></tr>{invoice_rows}</table></section>
</main></body></html>"""

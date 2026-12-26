"""The staff panel (server-rendered HTML)."""

import httpx
import pytest

from tests.conftest import extraction
from tests.integration.conftest import KEYS, PASSWORD, FakePlatform

pytestmark = [pytest.mark.anyio, pytest.mark.db]


async def panel_login(http: httpx.AsyncClient, email: str) -> httpx.Response:
    return await http.post("/panel/login", data={"email": email, "password": PASSWORD})


async def test_pages_redirect_to_login_without_session(http: httpx.AsyncClient) -> None:
    r = await http.get("/panel")
    assert r.status_code == 303
    assert r.headers["location"] == "/panel/login"


async def test_wrong_password_shows_the_same_generic_error(http: httpx.AsyncClient) -> None:
    wrong_password = await http.post(
        "/panel/login", data={"email": "admin@climasur.example", "password": "nope"}
    )
    unknown_email = await http.post(
        "/panel/login", data={"email": "nadie@nada.example", "password": "nope"}
    )
    assert wrong_password.status_code == unknown_email.status_code == 401
    assert "Email o contraseña incorrectos" in wrong_password.text
    assert "Email o contraseña incorrectos" in unknown_email.text


async def test_login_shows_the_users_company(http: httpx.AsyncClient) -> None:
    r = await panel_login(http, "mostrador@suministrosbahia.example")
    assert r.status_code == 303
    home = await http.get("/panel")
    assert home.status_code == 200
    assert "<h1>Hola</h1>" in home.text
    assert "Mostrador" in home.text
    assert "Suministros Bahía" in home.text
    assert "ClimaSur" not in home.text


async def test_logout_ends_the_session(http: httpx.AsyncClient) -> None:
    await panel_login(http, "admin@climasur.example")
    await http.post("/panel/logout")
    assert (await http.get("/panel")).status_code == 303


# --- simulador ----------------------------------------------------------------

ROUTED_ORDER = '{"intent": "order", "confidence": 0.9, "summary": "pedido"}'


async def test_simulator_runs_the_agent_and_shows_what_it_did(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    fake.script(
        ROUTED_ORDER,
        extraction([("20 sacos de cemento", "cemento gris saco", 20)]),
        "Hecho: 114,00 € más IVA.",
    )
    await panel_login(http, "mostrador@suministrosbahia.example")
    r = await http.post(
        "/panel/simulador/enviar", data={"contact": "+34600111222", "text": "20 sacos de cemento"}
    )

    assert r.status_code == 200
    assert "20 sacos de cemento" in r.text  # customer bubble
    assert "Hecho: 114,00 € más IVA." in r.text  # agent bubble
    assert "Confirmado en el ERP" in r.text  # run detail
    assert "find_customer" in r.text  # MCP tools used
    page = await http.get("/panel/simulador?contact=%2B34600111222")
    assert "Hecho: 114,00" in page.text  # the thread is kept


async def test_simulator_escapes_customer_html(http: httpx.AsyncClient, fake: FakePlatform) -> None:
    fake.script('{"intent": "other", "confidence": 0.9, "summary": "x"}')
    await panel_login(http, "mostrador@suministrosbahia.example")
    r = await http.post(
        "/panel/simulador/enviar",
        data={"contact": "+34600555666", "text": "<script>alert(1)</script>"},
    )
    assert "<script>alert(1)</script>" not in r.text
    assert "&lt;script&gt;" in r.text


async def test_simulator_only_accepts_demo_contacts_and_allowed_files(
    http: httpx.AsyncClient,
) -> None:
    await panel_login(http, "mostrador@suministrosbahia.example")
    other = await http.post(
        "/panel/simulador/enviar", data={"contact": "+34611222333", "text": "x"}
    )
    assert other.status_code == 422  # a ClimaSur number from Bahía's panel

    zipped = await http.post(
        "/panel/simulador/enviar",
        data={"contact": "+34600111222", "text": "mira"},
        files={"file": ("pedido.zip", b"PK\x03\x04", "application/zip")},
    )
    assert "no admitido" in zipped.text


# --- aprobaciones ---------------------------------------------------------------


async def _pending_order(http: httpx.AsyncClient, fake: FakePlatform) -> str:
    fake.script(
        ROUTED_ORDER,
        extraction([("3 palés de ladrillo macizo", "ladrillo macizo perforado", 3)]),
        "Recibido, un compañero lo revisa.",
    )
    r = await http.post(
        "/api/v1/channels/webchat/suministros-bahia/messages",
        json={"contact": "+34600333444", "text": "3 palés de ladrillo macizo"},
        headers={"X-Channel-Key": KEYS["suministros-bahia"]},
    )
    approval_id: str = r.json()["approval_id"]
    return approval_id


async def test_operator_sees_the_reasons_and_approves_from_the_panel(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    approval_id = await _pending_order(http, fake)
    await panel_login(http, "mostrador@suministrosbahia.example")

    queue = await http.get("/panel/aprobaciones")
    assert f"approval-{approval_id}" in queue.text
    assert "Importe superior a 300" in queue.text

    ok = await http.post(f"/panel/aprobaciones/{approval_id}/aprobar")
    assert "Aprobado" in ok.text and "creado en el ERP" in ok.text
    again = await http.post(f"/panel/aprobaciones/{approval_id}/aprobar")
    assert "Ya está en estado" in again.text
    assert len(fake.stores["suministros-bahia"].data.orders) == 3  # 2 seeded + 1


async def test_rejecting_needs_a_reason_and_tells_the_customer(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    approval_id = await _pending_order(http, fake)
    await panel_login(http, "mostrador@suministrosbahia.example")

    empty = await http.post(f"/panel/aprobaciones/{approval_id}/rechazar", data={"reason": " "})
    assert "Escribe el motivo" in empty.text
    r = await http.post(
        f"/panel/aprobaciones/{approval_id}/rechazar", data={"reason": "No servimos ese día"}
    )
    assert "Rechazado" in r.text

    thread = await http.get("/panel/simulador?contact=%2B34600333444")
    assert "Simulador" in thread.text  # the panel still works for this contact
    conv = await http.get("/panel/aprobaciones?estado=rejected")
    assert "No servimos ese día" in conv.text


async def test_other_company_cannot_act_on_the_approval_from_the_panel(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    approval_id = await _pending_order(http, fake)
    await panel_login(http, "admin@climasur.example")
    r = await http.post(f"/panel/aprobaciones/{approval_id}/aprobar")
    assert r.status_code == 404


# --- conversaciones -------------------------------------------------------------


async def test_conversation_timeline_shows_runs_and_who_approved(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    approval_id = await _pending_order(http, fake)
    await panel_login(http, "mostrador@suministrosbahia.example")
    await http.post(f"/panel/aprobaciones/{approval_id}/aprobar")

    listing = await http.get("/panel/conversaciones")
    assert "+34600333444" in listing.text
    conv_url = listing.text.split('href="/panel/conversaciones/')[1].split('"')[0]

    detail = await http.get(f"/panel/conversaciones/{conv_url}")
    assert "3 palés de ladrillo macizo" in detail.text  # customer message
    assert "Esperando aprobación" in detail.text  # what the agent decided then
    assert "Importe superior a 300" in detail.text  # and why
    assert "decidió <strong>Mostrador</strong>" in detail.text  # who approved it


async def test_other_company_gets_404_on_a_conversation(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    await _pending_order(http, fake)
    await panel_login(http, "mostrador@suministrosbahia.example")
    listing = await http.get("/panel/conversaciones")
    conv_id = listing.text.split('href="/panel/conversaciones/')[1].split('"')[0]

    await http.post("/panel/logout")
    await panel_login(http, "admin@climasur.example")
    assert (await http.get(f"/panel/conversaciones/{conv_id}")).status_code == 404
    assert "+34600333444" not in (await http.get("/panel/conversaciones")).text


# --- piloto ---------------------------------------------------------------------


async def test_pilot_page_shows_kpis_and_estimates_savings(
    http: httpx.AsyncClient, fake: FakePlatform
) -> None:
    await panel_login(http, "admin@suministrosbahia.example")
    empty = await http.get("/panel/piloto")
    assert "Todavía no hay mensajes" in empty.text

    fake.script(
        ROUTED_ORDER,
        extraction([("20 sacos de cemento", "cemento gris saco", 20)]),
        "Hecho: 114,00 € más IVA.",
    )
    await http.post(
        "/panel/simulador/enviar", data={"contact": "+34600111222", "text": "20 sacos de cemento"}
    )
    r = await http.get("/panel/piloto?dias=7&minutos=6&coste_hora=20")

    assert "100%" in r.text  # resolved without a person
    assert "114,00 €" in r.text  # order value
    assert "Resuelto solo" in r.text
    assert "Tiempo liberado" in r.text and "6 min" in r.text  # 1 message x 6 min
    assert "2,00 €" in r.text  # 0.1 h x 20 €
    odd = await http.get("/panel/piloto?dias=7&minutos=5&coste_hora=20")
    assert "1,67 €" in odd.text  # 5/60 h x 20 €: euros from exact hours, not rounded ones
    assert "el <strong>1</strong> mensaje resuelto" in odd.text

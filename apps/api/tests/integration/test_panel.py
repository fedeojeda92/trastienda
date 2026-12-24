"""The staff panel (server-rendered HTML)."""

import httpx
import pytest

from tests.conftest import extraction
from tests.integration.conftest import PASSWORD, FakePlatform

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
    assert "Hola, Paco" in home.text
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

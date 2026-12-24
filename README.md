# Trastienda

**Agentes de IA que trabajan en la trastienda de una pyme**: reciben los pedidos y las consultas que llegan por WhatsApp, email o chat; los preparan dentro del programa de gestión (ERP) de la empresa, y pasan a una persona solo lo que necesita criterio humano.

Es una plataforma **multi-empresa**: el mismo núcleo atiende a varias pymes, y cada una tiene sus datos aislados, sus reglas, su tono y su ERP.

> Proyecto preparado para la entrevista con Clearpoint (puesto *AI Solutions Engineer*).
> Las dos empresas de la demo son ficticias.

---

## Qué hace, en un ejemplo

Un cliente de **Suministros Bahía** (almacén de materiales) escribe por WhatsApp:

> *«Buenas! Mándame para mañana 20 sacos de cemento y 10 placas de pladur, gracias»*

En ~6 segundos, Trastienda:

1. **Clasifica** el mensaje: es un pedido.
2. **Extrae** el pedido con el LLM (también desde una **foto o un PDF**) y resuelve que «mañana» es el 24/12.
3. **Identifica al cliente** por su teléfono en el ERP: Construcciones Pérez Ruiz, con un 8% de descuento.
4. **Cruza cada línea con el catálogo y el stock** del ERP vía **MCP**, y calcula el precio con código, nunca con el LLM.
5. **Decide con reglas de la empresa**. Bahía confirma sola los pedidos de menos de 300 € de clientes conocidos con stock. ClimaSur quiere revisar todos.
6. **Crea el pedido en el ERP** (P-26-1003), o lo deja en la **cola de aprobación** con los motivos.
7. **Responde** en el tono de la empresa. Un guardrail comprueba que no invente importes ni diga «confirmado» cuando no lo está.

Todo queda trazado en **Langfuse** (cada paso, tokens y coste) y medido en el panel de KPIs del piloto. El coste medido con Gemini 3.5 Flash-Lite es de **~0,0025 USD por mensaje procesado**.

## Arquitectura

```mermaid
flowchart LR
    subgraph Canales
        WA[WhatsApp]:::soon
        EM[Email]:::soon
        WC[Chat web / simulador]
    end
    subgraph Trastienda["Trastienda (FastAPI)"]
        IN[Bandeja de entrada<br/>adaptadores de canal]
        GR[Guardrails<br/>inyección · PII]
        RT[Router<br/>intención]
        OA[Agente de Pedidos<br/>workflow por pasos]
        POL[Política por empresa<br/>código determinista]
        AP[Cola de aprobación<br/>humano en el bucle]
        GW[Gateway LLM<br/>fallback · reintentos · coste]
    end
    DB[(Postgres<br/>RLS por empresa)]
    LF[Langfuse<br/>trazas · coste]
    subgraph ERPs["ERP de cada empresa"]
        MCP1[MCP · Suministros Bahía]
        MCP2[MCP · ClimaSur]
    end
    LLM[Gemini / Claude / Ollama]

    WA & EM & WC --> IN --> GR --> RT --> OA
    OA --> POL
    POL -- importe/riesgo alto --> AP
    OA <-- herramientas MCP --> MCP1 & MCP2
    AP -- aprobado --> MCP1 & MCP2
    RT & OA --> GW --> LLM
    IN & OA & AP --> DB
    OA -.-> LF
    classDef soon stroke-dasharray: 4 4
```

### Decisiones clave (y por qué)

| Decisión | Por qué |
|---|---|
| **El LLM extrae y redacta; el código decide y calcula** | Los precios salen del ERP y los totales se calculan con `Decimal`. La decisión de comprometer a la empresa con un pedido la toma una política legible o una persona. Un error o una inyección del LLM nunca se convierte en un pedido gratis. |
| **Workflow por pasos, no un agente libre** | El camino es predecible, cada paso se traza y se testea por separado, y el coste por mensaje está acotado (2-3 llamadas al LLM). |
| **ERP vía MCP, detrás de un puerto (`ErpPort`)** | Integrar el ERP de otro cliente es levantar o adaptar su servidor MCP, sin tocar el agente. Si un cliente solo tiene API REST o CSV, se escribe otro adaptador. |
| **Escritura idempotente** (`create_order` con `idempotency_key`) | Un reintento tras un timeout, un doble clic o dos operadores a la vez terminan en **un solo** pedido en el ERP. |
| **Aislamiento con Row Level Security de Postgres** | La app trabaja con un rol restringido y `app.tenant_id` por transacción. Aunque una consulta olvide el `WHERE tenant_id`, Postgres no devuelve filas de otra empresa. Si falta el contexto, no se ve nada. |
| **Secretos fuera de la base de datos** | La config de cada empresa guarda el *nombre* de la variable con el token de su ERP, no el token. Las claves de canal se guardan hasheadas. |
| **Llamadas lentas fuera de transacciones** | El LLM y el ERP se llaman sin transacción abierta, para no retener conexiones ni bloqueos mientras el modelo piensa. |
| **Langfuse como detalle de implementación** | Los agentes solo conocen `Tracer`. Sin claves es un no-op, y los datos personales se enmascaran antes de salir (RGPD: minimización). |

## Qué hay en el repo

```
apps/
  api/                    La plataforma (FastAPI)
    app/agents/           Router y agente de Pedidos (extract → quoting → policy → reply)
    app/channels/         Mensaje normalizado; un adaptador por canal
    app/erp/              ErpPort + adaptador MCP
    app/llm/              Gateway multi-proveedor con fallback, reintentos y coste
    app/security/         Prompt injection, PII, autenticación
    app/services/         Bandeja de entrada, aprobaciones, KPIs
    app/db/ + migrations/ Modelo de datos y políticas RLS
    tests/                Unitarios y de integración (Postgres real + MCP real en memoria)
  erp-mcp/                ERP simulado de cada empresa, expuesto como servidor MCP
```

## Ejecutar en local

Requisitos: Python 3.12, [uv](https://docs.astral.sh/uv/), Docker y una API key de [Gemini](https://aistudio.google.com/) (tiene capa gratuita).

```bash
cp .env.example .env      # y completa GEMINI_API_KEY (y Langfuse, opcional)
make setup                # dependencias + hooks (ruff, gitleaks)
make up                   # Postgres
make migrate seed         # esquema con RLS + las dos empresas de la demo
make erp                  # terminal 1: los ERPs simulados (MCP) en :8100
make dev                  # terminal 2: la API en :8000 → http://localhost:8000/docs
```

O todo en contenedores, con las mismas imágenes que en producción: `make up-all`.

### Probarlo

```bash
set -a; . ./.env; set +a     # la clave de canal sale de .env, no se escribe a mano
curl -X POST localhost:8000/api/v1/channels/webchat/suministros-bahia/messages \
  -H "X-Channel-Key: $DEMO_CHANNEL_KEY_SUMINISTROS_BAHIA" -H "content-type: application/json" \
  -d '{"contact": "+34600111222", "text": "Mándame 20 sacos de cemento para mañana"}'
```

| Empresa | Usuario del panel | Reglas |
|---|---|---|
| Suministros Bahía | `mostrador@suministrosbahia.example` | Confirma sola < 300 € (cliente conocido, con stock) |
| ClimaSur | `admin@climasur.example` | Revisa todos los pedidos |

La contraseña es la de `DEMO_PASSWORD` en `.env`. Teléfonos de clientes de prueba: `+34600111222`, `+34600333444` y `+34600555666` (Bahía); `+34611222333` (ClimaSur). Un teléfono desconocido entra como cliente nuevo y siempre pasa por revisión.

## Calidad

```bash
make check   # ruff + mypy estricto + tests (los mismos pasos que CI)
```

- **46 tests** que cubren:
  - El ERP sobre el protocolo MCP real.
  - El agente de punta a punta con un LLM guionado: confirmación, umbral, stock, cliente desconocido, producto no reconocido, presupuesto → confirmación, guardrail de importes, inyección, idempotencia y ERP caído.
  - Integración con Postgres: RLS (lectura, escritura y contexto vacío), API, aprobaciones y aislamiento entre empresas.
- CI en GitHub Actions con Postgres real, comprobación de migraciones y build de las imágenes Docker.
- Pre-commit con **gitleaks**, que bloquea cualquier commit con secretos.

## Hoja de ruta

- [x] Núcleo multi-empresa, gateway LLM, ERP por MCP, agente de Pedidos, aprobaciones, KPIs
- [ ] Agente de Atención con RAG (tarifas, condiciones y horarios con citas)
- [ ] Evals por agente en CI con dataset versionado y umbral de calidad
- [ ] Panel web: simulador de WhatsApp, cola de aprobaciones y dashboard del piloto
- [ ] Agente de Cobros (facturas vencidas → recordatorios para aprobar)
- [ ] Adaptadores reales de WhatsApp Cloud API y email

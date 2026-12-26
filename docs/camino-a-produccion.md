# Camino a producción

Qué falta para que Trastienda atienda a clientes reales, en qué orden y por qué. Cada paso tiene un **criterio de «hecho»** comprobable. Al final, una tabla relaciona cada paso con lo que exige operar agentes de IA para empresas: integraciones, infraestructura, seguridad, observabilidad, calidad y productización.

> Las estimaciones de tiempo son **órdenes de magnitud** para planificar; se ajustan en el discovery con el sistema real de cada cliente.

## Punto de partida: qué ya está y no hay que rehacer

| Ya existe | Dónde |
|---|---|
| Agente de pedidos por pasos: el LLM entiende y redacta; el código calcula y decide | `apps/api/app/agents/orders/` |
| Integración con el ERP por **MCP** detrás de una interfaz (`ErpPort`), con escritura **idempotente** | `apps/api/app/erp/`, `apps/erp-mcp/` |
| **Multi-empresa** con Row Level Security en Postgres (falla cerrado) | `migrations/versions/0001_initial.py` |
| Humano en el bucle: cola de aprobaciones con motivos, bloqueo de fila e idempotencia | `app/services/approvals.py`, panel |
| Gateway LLM con fallback, reintentos y coste por llamada | `app/llm/` |
| Trazas (Langfuse, con datos personales enmascarados) y KPIs por empresa | `app/observability/`, `app/services/metrics.py` |
| Adaptador de **WhatsApp Cloud API** (firma verificada, reintentos sin duplicar, fotos, respuesta) | `app/channels/whatsapp.py` |
| Imágenes Docker multi-stage sin root, healthchecks, CI con Postgres real, gitleaks | `apps/*/Dockerfile`, `.github/workflows/ci.yml` |

Lo que sigue **agrega** sobre esta base; no la reescribe.

---

## Fase 1 · Infraestructura y despliegue (≈ 1 semana)

Objetivo: el mismo sistema que corre en la demo, alojado de forma fiable, segura y reproducible **en la UE**.

| # | Paso | Cómo | Por qué | Hecho cuando… |
|---|---|---|---|---|
| 1.1 | **Infraestructura como código** | Terraform (o la herramienta del proveedor) describe red, base, contenedores, secretos y DNS | Un entorno se recrea en minutos, se revisa en un PR y no depende de clics manuales | `terraform apply` levanta un entorno vacío desde cero |
| 1.2 | **Dos entornos: staging y producción** | Misma infraestructura, cuentas o proyectos separados, datos separados | Probar cada cambio antes de que llegue a un cliente | Cada merge a `main` despliega en staging automáticamente |
| 1.3 | **Contenedores gestionados en la UE** | Las mismas imágenes del CI en un servicio gestionado (p. ej. AWS ECS Fargate en Madrid o Irlanda; para empezar, un PaaS con región UE). Al menos **2 réplicas** de la API detrás de un balanceador que usa `/ready` | Disponibilidad y RGPD; desplegar lo probado, sin reescribir | Se puede tirar una réplica y el servicio sigue respondiendo |
| 1.4 | **Postgres gestionado** | Instancia en la UE con backups automáticos, recuperación a un instante (PITR) y réplica de standby | Un pedido o una conversación no se pueden perder | **Restauración probada**: se recupera un backup en un entorno aparte y la app arranca |
| 1.5 | **Secretos en un gestor** | Secrets Manager o equivalente; la app recibe solo los que necesita. La config de cada empresa ya guarda **nombres** de variables, no valores | Rotación sin tocar la base; control de quién lee qué | No hay ningún secreto en `.env` de producción ni en el repositorio |
| 1.6 | **Despliegue continuo (CD)** | GitHub Actions: build → push de imagen versionada → migraciones como paso de *release* → despliegue gradual. Autenticación por OIDC, sin claves de larga duración | Desplegar es aburrido y reversible | Rollback a la versión anterior en un comando |
| 1.7 | **Dominio y HTTPS** | Dominio propio, certificados gestionados, `APP_ENV=prod` (cookies solo por HTTPS) | Confianza y requisito de los webhooks de Meta | El panel y los webhooks responden solo por HTTPS |
| 1.8 | **Conector del ERP del cliente** | Si su ERP está en su oficina: un conector ligero **dentro de su red**, que sale hacia nosotros por un túnel con nombre o una VPN | No abrir puertos en la oficina del cliente | Las herramientas MCP responden desde su red sin reglas de entrada en su router |

**Costes operativos de esta fase:** del orden de decenas de euros al mes por cliente pequeño (contenedores + base gestionada + logs), más el uso del LLM, que se mide por mensaje (ver `propuesta-piloto.md`).

---

## Fase 2 · Seguridad y cumplimiento (≈ 1 semana, en paralelo a la 1)

| # | Paso | Cómo | Por qué | Hecho cuando… |
|---|---|---|---|---|
| 2.1 | **LLM con acuerdo de datos en la UE** | Plan de pago con DPA y procesamiento en la UE (p. ej. el modelo a través de la nube del proveedor en región europea). Nunca la capa gratuita con datos de clientes | RGPD; el plan de pago no entrena con los datos | DPA firmado y región fijada en la configuración |
| 2.2 | **RGPD operativo** | Registro de tratamientos, plazo de **retención** con borrado automático (p. ej. conversaciones a los N meses), procedimiento de acceso y borrado a petición, lista de subencargados (LLM, hosting, Langfuse) | Es lo primero que pregunta un cliente de salud o seguros | Un job borra lo vencido y está documentado quién trata qué |
| 2.3 | **Límites de uso y de gasto** | Rate limiting por empresa y por contacto; **tope diario de gasto de LLM** por empresa con alerta al 80 % | Evitar el *denial of wallet* y que un abuso agote la cuota | Un test demuestra que el mensaje 101 del minuto recibe 429 |
| 2.4 | **Endurecer el panel** | Cabecera CSP (mover los scripts en línea a un archivo), límite de intentos de login, **2FA** para administradores, token CSRF en formularios | Defensa en capas sobre lo que ya hay (escape de HTML, SameSite) | Un escaneo de cabeceras no da avisos |
| 2.5 | **Cadena de suministro** | Escaneo de dependencias e imágenes en el CI; gitleaks también en el CI (no solo en local); rama `main` protegida con revisión obligatoria | El pre-commit se puede saltar; el CI no | Un PR con una dependencia vulnerable o un secreto no se puede mergear |
| 2.6 | **Adjuntos** | Verificar la firma de bytes (`%PDF`, JPEG…) además del tipo declarado | El tipo lo declara quien envía | Un `.zip` renombrado a `.png` se rechaza |
| 2.7 | **Revisión externa** | Pentest básico antes del primer cliente regulado | Ojos nuevos encuentran lo que el equipo no ve | Informe con hallazgos cerrados |

---

## Fase 3 · Canales e integraciones reales (≈ 1-2 semanas por cliente)

| # | Paso | Cómo | Por qué | Hecho cuando… |
|---|---|---|---|---|
| 3.1 | **Activar WhatsApp** | Cuenta de WhatsApp Business del cliente, número verificado, webhook apuntando a producción; el adaptador ya existe | Es el canal principal de las pymes | Un mensaje real de un cliente llega, se procesa y recibe respuesta |
| 3.2 | **Confirmación al aprobar, por WhatsApp** | Cuando el equipo aprueba en el panel, la confirmación sale por el canal de origen. Fuera de la ventana de 24 h de WhatsApp, con **plantillas aprobadas** por Meta | Hoy se guarda en la conversación pero no se envía | El cliente recibe «Pedido P-… confirmado» aunque se apruebe al día siguiente |
| 3.3 | **Adaptador del ERP real** | Un servidor MCP por programa de gestión con las mismas herramientas. Según el sistema: API (días), base de datos en **solo lectura** + importación de pedidos (1-2 semanas) o exportaciones + la persona carga el pedido | El agente no cambia; cambia el enchufe | Las herramientas de lectura devuelven datos reales del cliente |
| 3.4 | **Escritura en el ERP, gradual** | Primero solo lectura; la escritura se activa cuando el piloto demuestra acierto, siempre con clave de idempotencia (o, si su ERP no la soporta, registro propio de claves enviadas) | Lo que escribe en el sistema del cliente es lo más delicado | Un reintento forzado no duplica el pedido en su ERP |
| 3.5 | **Email** (si el cliente lo usa) | Nuevo adaptador que produce el mismo `InboundMessage` | Patrón de adaptadores ya probado | Un email con un PDF adjunto genera el mismo flujo que un WhatsApp |

---

## Fase 4 · Fiabilidad y escalabilidad (≈ 1 semana)

| # | Paso | Cómo | Por qué | Hecho cuando… |
|---|---|---|---|---|
| 4.1 | **Separar recibir de procesar** | La recepción guarda y encola (cola gestionada o tabla de trabajos en Postgres); *workers* procesan con reintentos y backoff | Picos de mensajes sin bloquear la API; el webhook responde en milisegundos | Con 50 mensajes por minuto, la latencia de recepción no sube |
| 4.2 | **Reproceso sin duplicados** | Crear el `run_id` al recibir y guardarlo con el mensaje; un reproceso reutiliza la clave `run:<id>` | Hoy, una caída entre «crear pedido» y «guardar resultado» podría duplicarlo al reprocesar | Un test mata el proceso a mitad y el reproceso no duplica |
| 4.3 | **Mensajes sin procesar** | Job que detecta mensajes sin ejecución tras N minutos y los reencola o avisa a una persona | Ningún cliente se queda sin respuesta | Alerta si hay mensajes pendientes con más de 5 minutos |
| 4.4 | **Deduplicación de webhooks persistente** | El id de mensaje de Meta en una columna UNIQUE (hoy en memoria, por proceso) | Con varias réplicas, la memoria no se comparte | Un reintento de Meta a otra réplica no crea otro pedido |
| 4.5 | **Objetivos de servicio (SLO)** | Por ejemplo: 99,5 % de disponibilidad; el 95 % de las respuestas en menos de 15 s | Saber qué es «funcionar bien» y cuándo actuar | Panel con el SLO y su presupuesto de error del mes |

**Dimensionamiento de referencia:** 10.000 mensajes al día son unos 7 por minuto de media. El cuello de botella es el LLM (latencia y cuota), no la API ni la base. Coste de IA: 10-25 USD al día a ese volumen, vigilado por empresa.

---

## Fase 5 · Observabilidad (≈ 3-5 días)

| # | Paso | Cómo | Por qué | Hecho cuando… |
|---|---|---|---|---|
| 5.1 | **Langfuse en la UE** | Langfuse Cloud región UE o autoalojado; ya está integrado y enmascara datos personales | Ver paso a paso qué hizo el agente en cada mensaje | Cada ejecución tiene su traza enlazada desde el panel |
| 5.2 | **Logs estructurados** | JSON con `request_id`, empresa, ejecución y resultado; sin datos personales | Correlacionar un reclamo con su ejecución en segundos | Desde un `request_id` se llega a la traza y a la conversación |
| 5.3 | **Métricas y alertas** | Errores, p95 de latencia, **coste diario por empresa**, aprobaciones atascadas, % de rechazos, activaciones del guardrail | Enterarse antes que el cliente | Cada alerta tiene un responsable y una acción en el runbook |
| 5.4 | **Panel de operación** | Una vista interna con todas las empresas: volumen, errores, coste y SLO | Operar muchos clientes a la vez | Se ve de un vistazo qué cliente tiene problemas |

---

## Fase 6 · Calidad del agente (continua desde el piloto)

| # | Paso | Cómo | Por qué | Hecho cuando… |
|---|---|---|---|---|
| 6.1 | **Evals con casos reales** | Dataset versionado de mensajes anonimizados con su resultado correcto (extracción, producto, decisión). Corre contra el modelo real **antes de cada cambio de prompt o modelo**, con umbral (p. ej. 90 %) | Los tests prueban el código; las evals, el modelo | Un PR que baja el acierto no se puede mergear |
| 6.2 | **Cada error de producción se convierte en caso** | Los rechazos y reclamos se agregan al dataset | Lo que falló una vez no vuelve a pasar | El dataset crece cada semana |
| 6.3 | **Muestreo humano semanal** | Revisar al azar conversaciones, **incluidas las confirmadas sin persona** | Lo automático no lo mira nadie | % de acierto real publicado en el panel |
| 6.4 | **Editar antes de aprobar** | El operador corrige líneas en la tarjeta y se registra qué cambió | Medir «aprobado sin cambios» y aprender de las correcciones | El KPI aparece en el panel Piloto |
| 6.5 | **Calendario laborable por empresa** | Festivos y días de reparto en la configuración; una entrega en festivo va a revisión | Detectado en el ensayo: «el viernes» cayó en Año Nuevo | Un test con una fecha festiva |

---

## Fase 7 · Productización: de proyecto a plataforma

| # | Paso | Cómo | Por qué | Hecho cuando… |
|---|---|---|---|---|
| 7.1 | **Alta de empresas sin código** | Panel de administración interno: crear empresa, reglas, tono, conexión al ERP y al canal, usuarios. Hoy se hace con `make seed` | Dar de alta un cliente en horas, no en días | Un cliente nuevo se configura sin desplegar |
| 7.2 | **Plantilla de adaptador MCP** | Un esqueleto reutilizable con las herramientas estándar, sus tests de contrato y documentación | Cada integración nueva parte del 70 % ya hecho | Un adaptador nuevo pasa los tests de contrato |
| 7.3 | **Agente de Atención con RAG** | Documentos de la empresa (tarifas, condiciones, horarios) en fragmentos indexados en el mismo Postgres con **pgvector**; búsqueda híbrida (significado + palabras clave); respuestas **con cita** y paso a una persona si no hay fuente. Evals de recuperación y de fidelidad a la fuente | El siguiente agente; reutiliza canales, gateway, trazas y multi-empresa | Responde preguntas reales con la fuente citada |
| 7.4 | **Agente de Cobros** | Proceso programado: facturas vencidas del ERP (`list_overdue_invoices` ya existe) → recordatorios redactados → aprobación → envío | Agentes en segundo plano, no solo chat | Recordatorios aprobados salen por el canal del cliente |
| 7.5 | **Uso y facturación por empresa** | Los costes y volúmenes que ya se miden, agregados por mes | Modelo de negocio por uso o por volumen | Informe mensual por cliente generado automáticamente |

---

## Fase 8 · Operación y entrega

| # | Paso | Cómo | Por qué |
|---|---|---|---|
| 8.1 | **Runbook** | Qué hacer ante cada alerta: LLM caído, ERP caído, coste disparado, cola atascada | Responder igual de bien a las 3 de la mañana |
| 8.2 | **Proceso de release** | Changelog, versión semántica, despliegue gradual, ventana para cambios de prompt | Que un cambio de prompt sea tan controlado como uno de código |
| 8.3 | **Trabajo en equipo** | Diseño corto con interfaces antes de construir; tareas con «hecho» y tests; PRs pequeños con revisión; CI obligatorio | La calidad no depende de que una persona lo revise todo |
| 8.4 | **Documentación por cliente** | Qué está conectado, qué reglas tiene, contactos y acuerdos (SLA, DPA) | Mantener muchos clientes sin depender de la memoria de nadie |

---

## Orden recomendado para el primer cliente real

1. **Fase 1** (infraestructura) + **2.1-2.3** (DPA, RGPD y límites): sin esto no hay datos de clientes en el sistema.
2. **3.3** en **solo lectura** + **3.1** (WhatsApp): el piloto puede arrancar con el agente preparando y una persona aprobando todo.
3. **4.2-4.4** (reproceso y deduplicación) + **5.1-5.3** (observabilidad): antes de activar cualquier escritura automática.
4. **6.1-6.3** (evals y muestreo) durante las semanas del piloto: son los datos para decidir subir la automatización.
5. Fases 7 y 8 a medida que entran más clientes.

Del orden de **3 a 4 semanas** hasta el primer piloto real con un ERP con API; más si su sistema no la tiene (lo define la pregunta de integración del discovery).

---

## Relación con lo que exige el puesto

| Lo que se pide | Dónde se cubre |
|---|---|
| Agentes conectados a sistemas por APIs y **MCP** | Ya hecho; 3.3, 3.4, 7.2 |
| **Discovery**: viabilidad, alcance, tiempos y costes | `propuesta-piloto.md`; estimaciones por tipo de integración en 3.3; costes en Fase 1 y 4 |
| **Infraestructura**: seguridad, disponibilidad, escalabilidad, costes operativos | Fases 1, 2 y 4 |
| **Observabilidad** de ejecución, calidad y coste | Fase 5; métricas por empresa ya existentes |
| **Componentes reutilizables / productización** | Fase 7 (alta sin código, plantilla de adaptador, nuevos agentes sobre el mismo núcleo) |
| **Coordinación técnica y delivery** | Fase 8; CI y revisiones ya activos |
| Backend, bases de datos, **cloud, contenedores, seguridad** | Ya hecho en local; Fases 1-2 lo llevan a la nube |
| Plataformas **SaaS multi-cliente** | RLS ya hecho; 7.1, 7.5 |
| **RAG**, **evaluación de agentes**, **Langfuse** | 7.3; 6.1-6.3; 5.1 |

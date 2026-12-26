# Trastienda en una pyme: costes, piloto y discovery

Una página para decidir si vale la pena y cómo empezar. Los datos **medidos** salen de la demo; los **supuestos** se reemplazan por los del cliente en la semana 0 del piloto.

## 1. Modelo de costes

### Lo que cuesta

| Concepto | Coste | Origen |
|---|---|---|
| IA por mensaje procesado | **0,001 – 0,0025 USD** | **Medido** en la demo con Gemini 3.5 Flash-Lite (2-3 llamadas por mensaje, tokens reales de razonamiento incluidos) |
| IA para 1.000 mensajes al mes | **≈ 1 – 2,5 USD** | Medido × volumen |
| Infraestructura por cliente | **Decenas de euros al mes** (un servidor pequeño en la UE + Postgres gestionado) | Orden de magnitud; se confirma con el proveedor elegido |
| Implantación y mantenimiento | Lo que fije la propuesta comercial | Fuera de este modelo |

La IA **no es el coste relevante**: incluso multiplicando por 10 el precio del modelo, son decenas de euros al mes. Lo que decide la rentabilidad es **cuánto trabajo manual se libera**.

### Lo que ahorra (fórmula y ejemplo)

```
Ahorro mensual ≥ mensajes resueltos sin persona × minutos que costaba cada uno a mano × coste por hora
```

| Supuesto (ejemplo: almacén de materiales) | Valor |
|---|---|
| Pedidos y consultas al mes | 1.000 |
| Resueltos sin una persona | 50 % (en la demo: 50-56 %) |
| Minutos por mensaje a mano (leer, buscar en el ERP, pasar el pedido, responder) | 6 |
| Coste por hora de esa persona | 20 € |
| **Ahorro** | 500 × 6 min = **50 h/mes ≈ 1.000 €/mes** |

Es un **piso**, porque no cuenta:
- los pedidos que se revisan pero ya llegan armados;
- los pedidos de noche y fin de semana que hoy se pierden;
- responder en segundos en vez de horas.

El panel **Piloto (KPIs)** hace esta misma cuenta con los datos reales del cliente.

## 2. Plan de piloto (4 semanas)

Un solo proceso (pedidos por WhatsApp), con la gente y el ERP que la empresa ya tiene. El riesgo sube solo cuando los datos lo justifican.

| Semana | Qué hacemos | El agente puede… |
|---|---|---|
| **0** | Discovery (sección 3). **Medimos el «antes»**: volumen, minutos por pedido, tiempo de respuesta, pedidos fuera de horario. Conectamos su ERP (servidor MCP o adaptador) en modo lectura. | Nada todavía |
| **1-2** | El agente prepara **todos** los pedidos y **una persona aprueba cada uno**. Ajustamos palabras clave del catálogo y reglas con los casos reales. | Preparar, nunca confirmar solo |
| **3** | Confirmación automática **solo** para pedidos pequeños de clientes conocidos con stock, si en las semanas 1-2 se aprobaron casi siempre. | Confirmar pedidos pequeños |
| **4** | Informe **antes / después** con el panel Piloto y decisión: ampliar, ajustar o parar. | Según los datos |

**Criterios de éxito, acordados antes de empezar** (valores de ejemplo, se fijan con el cliente):
- Al menos un **40 %** de mensajes resueltos sin una persona.
- Al menos un **95 %** de los pedidos preparados se aprueban (no se rechazan). Medir «aprobado sin cambios» requiere poder editar antes de aprobar, que es la siguiente mejora del panel.
- **Ningún pedido erróneo** creado en el ERP.
- Respuesta al cliente en menos de **30 s**, 24/7.

**Qué protege a la empresa durante el piloto:** nada se escribe en su ERP sin una regla explícita o una persona; cada decisión queda registrada con sus motivos; y la confirmación automática se apaga con un cambio de configuración, sin tocar código.

## 3. Discovery: qué preguntamos antes de proponer nada

Una reunión de una hora con quien hace hoy el trabajo (no solo con el dueño).

**El proceso y su volumen**
- ¿Cuántos pedidos o consultas entran al día, por qué canal y a qué hora? ¿Cuántos llegan fuera de horario?
- Cuéntame el último pedido de principio a fin: ¿qué haces, en qué programa, cuánto tardas?
- ¿Qué parte se repite siempre igual y qué parte requiere criterio?

**Los sistemas**
- ¿Qué programa de gestión usan? ¿Tiene API, exportaciones o acceso a su base de datos? *(Define si hay servidor MCP, adaptador o un paso intermedio.)*
- ¿Dónde están el catálogo, los precios por cliente y el stock? ¿Están al día?

**Las reglas**
- ¿Quién puede confirmar un pedido y hasta qué importe? ¿Qué hace que un pedido «necesite que lo mire alguien»?
- ¿Cómo se calculan descuentos y portes? ¿Hay excepciones que solo sabe una persona?

**Datos y riesgos**
- ¿Qué datos personales pasan por estos mensajes? ¿Quién debe poder verlos?
- ¿Qué sería un error grave? *(Ejemplo: confirmar sin stock, precio equivocado.)*

**El éxito**
- Si dentro de un mes esto funciona, ¿qué ha cambiado para ti? ¿Qué número miraríamos?

### Cómo elegimos el primer proceso

El primero se gana con datos, no con ambición. Puntuamos cada candidato del 1 al 5:

| Criterio | Pregunta |
|---|---|
| **Volumen** | ¿Pasa muchas veces al día? |
| **Repetitivo** | ¿Se hace casi siempre igual? |
| **Riesgo acotado** | ¿Un error se puede frenar antes de que cueste dinero (aprobación humana)? |
| **Datos accesibles** | ¿Podemos leer lo que hace falta de sus sistemas? |
| **Medible** | ¿Podemos medir el antes y el después? |

Se empieza por el de mayor puntuación, aunque no sea el más vistoso.

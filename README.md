# Candado · reglas para tu agente de plata

**La capa de reglas entre cualquier agente de IA y tu cuenta:** lo rutinario sale solo, lo importante te pregunta y lo peligroso se bloquea, siempre con su explicación.

Prototipo del equipo Overfit para el reto "Banca agéntica" de Belo (Hackathon 30X), iniciado el 27 de noviembre de 2026, después del kickoff. Usa **una cuenta ficticia y dinero simulado**. No es un producto de Belo.

**Demo en línea:** <https://candado-328733953357.us-central1.run.app> (con agente conectable por MCP). Copia sin servidor, solo con el recorrido: <https://candado-banca-agentica.vercel.app>.

```mermaid
flowchart LR
    A["Tu agente de IA<br/>(Claude, Cursor…)"] -- "MCP: leer y proponer" --> C{"Candado<br/>tus reglas"}
    C -- "sale solo" --> B[("Belo<br/>simulado")]
    C -- "decides tú" --> P["Tu pantalla"]
    P -- "apruebas" --> B
    C -- "bloqueado" --> X["Recibo con motivos"]
```

## Pruébalo en 3 pasos

1. **Recorrido guiado:** 8 situaciones (ahorro para impuestos, un cambio que no conviene, una factura tramposa, un cobro raro…). El agente del recorrido sigue un guion; el candado que decide es real.
2. **Cambia tus reglas** en la pestaña *Reglas* y vuelve a probar.
3. **Conecta un agente real:** en la pestaña *Tu agente*, copia la dirección y agrégala en Claude (*Configuración → Conectores → Agregar conector personalizado*). Luego pídele, por ejemplo, «Me pagaron. Ordena mi plata según mis reglas».

## Cómo responde al reto

| El reto pide | Candado |
| --- | --- |
| Reglas claras | La persona las edita: montos automáticos, presupuesto, destinatarios, reserva, ahorro y qué hacer ante lo desconocido |
| Control humano | El agente no tiene cómo aprobar. Cada aprobación sirve una vez, vence y se vuelve a revisar |
| Transparencia | Cada recibo dice qué, cuánto y por qué; bitácora encadenada |
| Agente de punta a punta | Cualquier cliente MCP propone; la regla o la persona decide; la operación se ejecuta en el simulador |

## Junto al MCP de Belo

Según su guía del hackathon, el MCP de Belo pide que la persona apruebe cada operación con un código por correo. Candado agrega lo que va antes: **reglas propias** que deciden qué puede salir solo, qué merece una pregunta y qué ni siquiera debe llegarte.

**Esta versión no se conecta al MCP real de Belo.** El simulador imita sus operaciones (saldos, movimientos, contactos, alcancías, direcciones de depósito, transferencias y cambios) y suma las de tarjeta que Belo anuncia. Para conectarlo hay que escribir una clase con los métodos de [`candado/port.py`](candado/port.py) sobre sus herramientas.

## Cómo decide

| Situación | Resultado |
| --- | --- |
| Dentro de los límites, destinatario conocido, pedido tuyo | Sale solo |
| Sobre el monto automático, el límite de 24 horas o el presupuesto de 30 días | Pregunta |
| Pago repetido o que deja sin cubrir un pago próximo | Pregunta |
| Cambio que no se recupera antes de que necesites la plata | Pregunta y muestra la pérdida estimada |
| Envío a una dirección cripto | Siempre pregunta: no se puede revertir |
| Apartar en tu alcancía hasta el porcentaje que fijaste | Sale solo |
| Orden nacida de un documento, o tras leer documentos o movimientos | Pregunta (configurable: bloquear). Congelar la tarjeta sigue permitido |
| Destinatario nuevo | Bloquea (configurable: preguntar) |
| Sobre el máximo, sin saldo, tocando la reserva, sin precio o agente en pausa | Bloquea |
| Descongelar la tarjeta | Pregunta; desde contenido externo, bloquea |

## Seguridad

- **Dos llaves distintas.** Tu navegador tiene una cookie; tu agente, una dirección. De la cookie sale la llave del agente, pero no al revés.
- **El agente solo lee y propone.** Aprobar, rechazar, pausar y cambiar reglas no existen como herramientas.
- **El texto ajeno no manda.** Tras leer la bandeja o los movimientos, nada sale solo (salvo congelar la tarjeta) hasta que tú empieces una conversación nueva.
- **La aprobación está atada** a la propuesta y a sus advertencias: vence en 15 minutos, se revisa otra vez y se anula si el precio empeora.

## En tu computadora

Necesita Python 3.11 o superior (probado con 3.11 y 3.14). El servidor, el recorrido, el MCP y las pruebas no tienen dependencias.

La pantalla, en <http://localhost:8000>:

```powershell
python -m webapp
```

El recorrido en la terminal (con `--interactive` apruebas tú; con `--live` usa precios en vivo):

```powershell
python demo.py
```

Las pruebas:

```powershell
python -m unittest discover -s tests -t .
```

### Chat dentro de la web (opcional, apagado en las demos publicadas)

Además de conectar tu propio agente, la web puede mostrar un chat con Claude (`claude-opus-5-5`) si hay credencial. Cada mensaje cuesta dinero (US$4 por millón de tokens de entrada y US$20 por millón de salida); hay un tope de 15 mensajes por visita y 200 por arranque (`CANDADO_IA_LIMITE`). El adaptador se comprobó con el SDK 2.14.0 contra una API falsa local; todavía no con el modelo real.

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

```powershell
$env:ANTHROPIC_API_KEY = Read-Host "Pega tu clave de la API de Claude"
```

```powershell
.venv\Scripts\python -m webapp
```

## Desplegar

### Con servidor en Google Cloud Run (la demo principal)

Desde [Cloud Shell](https://shell.cloud.google.com), en un proyecto con facturación activa (la prueba gratuita sirve):

```bash
bash deploy.sh ID_DEL_PROYECTO
```

- Pide confirmación, activa las API, da a la cuenta de construcción de Google el rol Cloud Run Builder, crea una cuenta de servicio sin permisos extra para ejecutar la demo y la deja **abierta a cualquiera con el enlace**.
- Crea una vez el secreto que firma las llaves (`CANDADO_SECRETO`) y lo conserva.
- Una sola instancia, que se apaga cuando no hay visitas: las cuentas de la demo vuelven al inicio, pero la dirección del agente sigue sirviendo.
- No pide claves de pago. Con `CON_CLAUDE=1` pide una de Claude, que se paga aparte a Anthropic.

### Sitio sin servidor (la copia en Vercel)

[`build_site.py`](build_site.py) arma `public/` y el mismo motor corre en el navegador con [Pyodide](https://pyodide.org). [`vercel.json`](vercel.json) fija la construcción y las cabeceras; cada `git push` a `main` lo actualiza. Ahí no hay MCP, cada pestaña empieza de cero, el candado corre en el equipo de quien visita y el código que viaja en `app.zip` se puede descargar.

## Límites conocidos

- Todo vive en memoria: al reiniciar se pierden cuentas, propuestas y bitácora.
- La persona es quien tiene la cookie: un producto real debe autenticarla antes de aprobar.
- Quien tenga la dirección de tu agente puede leer esa cuenta de demo y proponer, nunca aprobar. Con las reglas por defecto, una propuesta pequeña puede salir sola.
- La defensa contra instrucciones inyectadas no las detecta: limita lo que se puede hacer con ellas. Con un agente por MCP, Candado solo sabe que leyó texto ajeno si lo leyó a través de sus herramientas; si se lo pegas tú en la conversación, cuentan tus reglas de montos y destinatarios.
- El cálculo de "no se recupera a tiempo" es una estimación con precios y rendimientos constantes. No es una recomendación financiera.
- Rendimientos del simulador (10 % en USDT, 0 % en PERt): valores de ejemplo, no tasas de Belo.
- Los límites y el presupuesto solo cuentan lo que pasó por este candado.
- La bitácora detecta ediciones y borrados intermedios, no que se recorte el final o se reescriba entera.
- No hay límite de peticiones por segundo; sí topes por visita.

## Datos

- [`belo_sim/data/price_snapshot.json`](belo_sim/data/price_snapshot.json): copia de la [API pública de precios de Belo](https://api.belo.app/public/price), 27 de noviembre de 2026, 19:12 (UTC−5). `--live` o `LIVE_PRICES=1` consultan la API y avisan si caen a la copia.
- [`belo_sim/data/demo_account.json`](belo_sim/data/demo_account.json): cuenta, contactos, alcancías, documentos y tarjeta inventados.
- La demo usa una fecha fija (27 de noviembre de 2026) para que las cifras no cambien según el día.

## Estructura

```
candado/       reglas, política, aprobaciones, recibos, bitácora y herramientas del agente
belo_sim/      simulador de Belo y precios
webapp/        servidor, pantalla, MCP, llaves y puente para la versión sin servidor
agente/        bucle del chat opcional y adaptador de Claude
scenario.py    recorrido que comparten la terminal y la web
demo.py        recorrido en la terminal
build_site.py  arma el sitio sin servidor
deploy.sh      despliegue en Google Cloud Run
tests/         136 pruebas, incluidos intentos de saltarse las reglas
```

## Uso de IA

El código y este documento se escribieron con asistencia de Claude Code. Los agentes que se conectan por MCP son modelos de IA elegidos por la persona; el recorrido guiado no usa IA.

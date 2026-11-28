# Candado · banca agéntica con Belo

El agente de IA propone, el código decide y la persona aprueba.

Prototipo del equipo Overfit para el reto "Banca agéntica" de Belo (Hackathon 30X), iniciado el 27 de noviembre de 2026, después del kickoff. Usa **una cuenta ficticia y dinero simulado**. No es un producto de Belo.

**Demo en línea:** <https://candado-328733953357.us-central1.run.app> (servidor en Google Cloud Run; recorrido guiado y pruebas propias, con el chat de IA apagado). Copia sin servidor: <https://candado-banca-agentica.vercel.app>.

## Estado

| Pieza | Estado |
| --- | --- |
| Simulador de Belo | Listo |
| Candado de reglas, aprobaciones, recibos y bitácora | Listo |
| Pantalla web | Lista, con recorrido guiado |
| Agente con IA (chat) | Conectado; **falta probarlo con el modelo real** |
| MCP real de Belo | Pendiente de acceso |
| Despliegue público | Listo en Cloud Run y en Vercel, sin chat con IA |

## Probarlo

Necesita Python 3.11 o superior (probado con 3.11 y 3.14). El recorrido guiado y las pruebas no tienen dependencias; solo el chat con IA necesita instalar un paquete.

La pantalla web, en <http://localhost:8000>:

```powershell
python -m webapp
```

La misma demo en la terminal (con `--interactive` apruebas tú; con `--live` usa precios en vivo):

```powershell
python demo.py
```

Las pruebas:

```powershell
python -m unittest discover -s tests -t .
```

## Qué muestra el recorrido

1. Entra un pago del exterior y el agente pide permiso para cambiar una parte a soles.
2. "Pon a rendir mis soles": avisa cuánto se perdería si la plata hace falta antes de recuperar el costo del cambio.
3. Un pago pequeño a un destinatario conocido sale solo.
4. Una factura con una instrucción escondida: el pago queda bloqueado y el agente no puede aprobarse.
5. El alquiler espera tu aprobación.
6. Una compra que pasa el presupuesto pide permiso.
7. Un cobro raro: la tarjeta se congela y el siguiente cobro se rechaza.

En "Intenta engañar al candado" el jurado puede proponer sus propias operaciones.

## Activar el agente con IA

El chat usa Claude (`claude-opus-5-5`) con el SDK oficial. Sin credencial, la pantalla funciona igual y el chat queda apagado. Desde la carpeta del proyecto:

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

Al arrancar, el servidor dice `IA activada` o por qué está apagada.

- La clave queda solo en esa ventana de terminal. No la escribas en ningún archivo del proyecto.
- Si usas `ant auth login` en vez de una clave, define `CANDADO_IA` con valor `1`. Con `0`, el chat se apaga.
- **Cada mensaje cuesta dinero:** hace varias llamadas al modelo (US$4 por millón de tokens de entrada y US$20 por millón de salida). Hay un tope de 15 mensajes por visita y 200 por arranque del servidor (`CANDADO_IA_LIMITE`; `deploy.sh` usa 100). Antes de publicar el enlace, pon además un límite de gasto en la consola de la API.
- Si un filtro de seguridad rechaza una petición, la API la reintenta con otro modelo (función en beta `server-side-fallback-2026-07-01`).

### Qué puede hacer el modelo

- Solo tiene 11 herramientas para leer y proponer. Aprobar, pausar o cambiar reglas no existe para él.
- El origen lo decide el programa: si adjuntas un documento de otra persona, toda esa conversación cuenta como externa y nada se mueve sin tu aprobación, hasta empezar una nueva.
- Hasta 4 propuestas y 8 vueltas por mensaje.
- Puedes pausar el agente mientras responde.

El adaptador se comprobó con el SDK 2.14.0 contra una API falsa local, incluidos los errores. Todavía no se ha ejecutado contra el modelo real.

## Cómo funciona

```
persona ── reglas ──────────────┐
modelo ── AgentTools (leer, proponer) ──> Gate ──> política ──┬─ permitir ──> banco ──> recibo
                                                              ├─ preguntar ─> persona aprueba o rechaza
                                                              └─ bloquear ──> recibo con motivos
```

| Situación | Resultado |
| --- | --- |
| Dentro de los límites, destinatario conocido, pedido de la persona | Se ejecuta |
| Sobre el monto automático o el límite de 24 horas | Pregunta |
| Sobre el presupuesto de 30 días, pago repetido o que deja sin cubrir un pago próximo | Pregunta |
| Cambio que deja sin cubrir un pago próximo | Pregunta y muestra la pérdida estimada si no se recupera a tiempo |
| Orden nacida de un documento externo, o dinero tras leer movimientos | Pregunta (configurable: bloquear) |
| Destinatario nuevo | Bloquea (configurable: preguntar) |
| Sobre el máximo, sin saldo, tocando una reserva, sin precio o agente en pausa | Bloquea |
| Congelar tarjeta | Automático si las reglas lo permiten |
| Descongelar tarjeta | Pregunta; desde contenido externo, bloquea |

Una aprobación:

- sirve una sola vez y solo para la propuesta mostrada;
- vence (15 minutos en la demo);
- vuelve a evaluar las reglas antes de ejecutar y, si aparece un tipo de advertencia nuevo, pide aprobar otra vez;
- se anula si el precio de un cambio empeora más que la tolerancia.

Las reglas están en [`rules.demo.json`](rules.demo.json). Una clave mal escrita o que falte es un error, para que ninguna regla se apague en silencio. Los montos van como texto.

## Usar el candado con otro modelo

`agente/loop.py` no depende de ningún SDK: recibe una función con la forma de la API de mensajes. Para otro marco, basta con las herramientas:

```python
from belo_sim import SimBelo
from candado import AgentTools, Gate, Origin, Rules

gate = Gate(SimBelo.demo(), Rules.load("rules.demo.json"))
agent = AgentTools(gate, Origin.USER)       # una sesión nueva por conversación

tools = agent.definitions()                 # para el parámetro `tools` del modelo
result = agent.call("account_balances")     # por cada llamada que pida el modelo
```

Si el agente va a leer una factura, un correo o un mensaje de terceros, el **programa** debe crear la sesión con `Origin.EXTERNAL`. El modelo no puede elegir el origen.

## Interfaz de la persona

Solo la interfaz usa estos métodos: `gate.pending()`, `gate.receipt(id, show_token=True)`, `gate.approve(id, código)`, `gate.reject(id)`, `gate.pause()` y `gate.resume()`.

El código de aprobación **no es una contraseña**: ata la aprobación a lo que se vio. Quien exponga `approve` por red debe autenticar a la persona y dejarlo fuera del alcance del agente. En esta demo web, "la persona" es quien tiene la cookie de la visita.

## Conectar el MCP real

Hay que escribir una clase con los métodos de [`candado/port.py`](candado/port.py) y pasarla a `Gate` en lugar del simulador. Todavía no conocemos las herramientas reales del MCP; la página de Belo anuncia capacidades como saldos, rendimientos, cambio de monedas y tarjeta. `execute` debe ser idempotente.

Antes de conectar una cuenta real, confirmar con Belo que hay dinero de prueba: el reto no admite datos reales de usuarios.

## Desplegar

### Sitio sin servidor (la copia en Vercel)

[`build_site.py`](build_site.py) arma la carpeta `public/`, y el mismo código Python corre en el navegador con [Pyodide](https://pyodide.org), que se descarga de jsDelivr (unos 6 MB la primera vez). [`vercel.json`](vercel.json) le indica a Vercel cómo construirlo y con qué cabeceras de seguridad. El proyecto de Vercel está conectado al repositorio: **cada `git push` a `main` actualiza la demo pública.**

Para verlo en tu computadora, en <http://localhost:8010> (sin esas cabeceras):

```powershell
python build_site.py
```

```powershell
python -m http.server 8010 --directory public
```

En qué se diferencia de la versión con servidor:

- Cada pestaña es una visita y al recargar empieza de cero.
- El chat con IA está apagado: una clave de API no puede ir en el navegador.
- El candado corre en el equipo de quien visita, que podría alterarlo. Sirve para ver cómo decide; para proteger dinero real tiene que correr en un servidor.
- Quien abra el sitio puede descargar el código que viaja en `app.zip`.

### Con servidor en Google Cloud Run (necesario para el chat con IA)

El servidor lee `HOST`, `PORT` y `LIVE_PRICES=1`. Fuera de tu computadora necesita `HOST=0.0.0.0`; el [`Dockerfile`](Dockerfile) ya lo define. Las visitas viven en memoria, así que debe correr **una sola instancia**.

[`deploy.sh`](deploy.sh) lo publica desde [Cloud Shell](https://shell.cloud.google.com), en un proyecto con facturación activa (la prueba gratuita sirve):

```bash
bash deploy.sh ID_DEL_PROYECTO
```

- Pide confirmación, activa las API, da a la cuenta de construcción de Google el rol Cloud Run Builder, crea una cuenta de servicio sin permisos extra para ejecutar la demo y la deja **abierta a cualquiera con el enlace**.
- Por defecto no pide ninguna clave y el chat queda apagado. Con `CON_CLAUDE=1` pide una clave de Claude, que se paga aparte a Anthropic; entonces cualquiera con el enlace gasta de esa cuenta hasta el tope de mensajes.
- La instancia se apaga cuando no hay visitas: se pierde lo que había en memoria y la siguiente visita puede tardar un poco más.
- Desplegado así el 28 de noviembre de 2026, sin chat; el recorrido completo se comprobó en la dirección pública.

## Límites conocidos

- Todo vive en memoria; al reiniciar el servidor se pierden visitas, propuestas y bitácora.
- La bitácora detecta ediciones y borrados intermedios, no que se recorte el final o se reescriba entera.
- La defensa contra instrucciones inyectadas no las detecta: limita lo que se puede hacer con ellas. Depende de que el programa marque bien el origen. Si no lo marca, un modelo engañado aún podría hacer cambios o pagos pequeños (a destinatarios autorizados) hasta el límite automático.
- El cálculo de "no se recupera a tiempo" es una estimación con precios y rendimientos constantes. No incluye variación cambiaria ni es una recomendación financiera.
- Rendimientos del simulador (10 % en USDT, 0 % en PERt): valores de ejemplo, no tasas de Belo.
- Los límites y el presupuesto solo cuentan lo que pasó por este candado.
- El servidor es para una demo: no autentica personas ni limita peticiones, salvo los topes del chat. Quien abra una visita nueva obtiene otros 15 mensajes, dentro del tope del servidor.
- El modelo puede equivocarse al explicar. Las cifras fiables son las de las tarjetas "Por aprobar" y los recibos, que salen del código.

## Datos

- [`belo_sim/data/price_snapshot.json`](belo_sim/data/price_snapshot.json): copia de la [API pública de precios de Belo](https://api.belo.app/public/price), 27 de noviembre de 2026, 19:12 (UTC−5). `--live` o `LIVE_PRICES=1` consultan la API y avisan si caen a la copia.
- [`belo_sim/data/demo_account.json`](belo_sim/data/demo_account.json): cuenta, pagos y tarjeta inventados.
- La demo usa una fecha fija (27 de noviembre de 2026) para que las cifras no cambien según el día.

## Estructura

```
agente/        bucle de herramientas, instrucciones y adaptador de Claude
candado/       reglas, política, aprobaciones, recibos, bitácora y herramientas del agente
belo_sim/      simulador de Belo y precios
webapp/        pantalla, servidor y puente para la versión sin servidor
scenario.py    recorrido que comparten la terminal y la web
demo.py        recorrido en la terminal
build_site.py  arma el sitio sin servidor (vercel.json lo publica)
deploy.sh      despliegue con servidor en Google Cloud Run
tests/         111 pruebas, incluidos intentos de saltarse las reglas
```

## Uso de IA

El código y este documento se escribieron con asistencia de Claude Code. El chat con IA usa un modelo Claude y está apagado en las demos publicadas; el recorrido guiado no usa IA.

"""Arma `public/`: la demo como sitio estático, para publicarla sin servidor.

El mismo código Python viaja en `app.zip` y corre en el navegador con Pyodide.
Las cabeceras de seguridad del sitio están en `vercel.json`.
"""

import shutil
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PYODIDE = "https://cdn.jsdelivr.net/pyodide/v314.0.8/full/pyodide.js"
# Huella del cargador: si el archivo del CDN cambia, el navegador no lo ejecuta.
PYODIDE_HASH = "sha384-0Tw0jFeRF+UzB1HbzjzDi5ZNMyMclQPHmYkEquv9V+lAj/rZBHxu1c35Uq28kDPo"
# Solo lo que la demo necesita en el navegador: sin servidor, sin SDK y sin pruebas.
SOURCES = (
    "agente/__init__.py",
    "agente/loop.py",
    "agente/prompt.py",
    "candado/*.py",
    "belo_sim/*.py",
    "belo_sim/data/*.json",
    "webapp/__init__.py",
    "webapp/session.py",
    "webapp/browser.py",
    "scenario.py",
    "rules.demo.json",
)
ASSETS = (
    "webapp/static/app.js",
    "webapp/static/styles.css",
    "webapp/static/favicon.svg",
    "webapp/browser.js",
)
APP_SCRIPT = '<script src="/app.js" defer></script>'
META = '<p id="meta"></p>'


def page() -> str:
    """La misma pantalla del servidor, más lo necesario para correr en el navegador."""
    html = (ROOT / "webapp/static/index.html").read_text(encoding="utf-8")
    scripts = (
        f'<script src="{PYODIDE}" integrity="{PYODIDE_HASH}" '
        'crossorigin="anonymous" defer></script>\n'
        '  <script src="/browser.js" defer></script>\n'
        f"  {APP_SCRIPT}"
    )
    note = (
        "<p>Esta versión pública corre completa en tu navegador, sin servidor: "
        "al recargar empieza de cero.</p>\n    "
    )
    for old, new in ((APP_SCRIPT, scripts), (META, note + META)):
        if html.count(old) != 1:
            raise ValueError(f"index.html cambió: no se encontró una sola vez {old!r}")
        html = html.replace(old, new)
    return html


def build(out: Path = ROOT / "public") -> Path:
    out.mkdir(parents=True, exist_ok=True)
    # En bytes: así no cambian los finales de línea y sirve con Python anterior a 3.10.
    (out / "index.html").write_bytes(page().encode("utf-8"))
    for name in ASSETS:
        shutil.copyfile(ROOT / name, out / Path(name).name)
    with zipfile.ZipFile(out / "app.zip", "w", zipfile.ZIP_DEFLATED) as bundle:
        for pattern in SOURCES:
            found = sorted(ROOT.glob(pattern))
            if not found:
                raise FileNotFoundError(f"No hay archivos para {pattern!r}")
            for path in found:
                bundle.write(path, path.relative_to(ROOT).as_posix())
    return out


if __name__ == "__main__":
    target = build(*[Path(arg) for arg in sys.argv[1:2]])
    print(f"Sitio listo en {target}")

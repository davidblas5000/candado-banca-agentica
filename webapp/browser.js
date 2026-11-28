"use strict";

// La demo publicada no tiene servidor: el mismo código Python corre aquí, con Pyodide.
// app.js usa window.candadoSend en lugar de hacer peticiones.
(() => {
  const story = document.getElementById("guide-story");

  async function start() {
    story.textContent = "Preparando la demo en tu navegador. La primera vez tarda unos segundos.";
    // loadPyodide viene del script del CDN que carga index.html.
    const [python, response] = await Promise.all([loadPyodide(), fetch("/app.zip")]);
    if (!response.ok) throw new Error(`app.zip respondió ${response.status}`);
    python.unpackArchive(await response.arrayBuffer(), "zip", { extractDir: "/app" });
    python.runPython(`
import sys
sys.path.insert(0, "/app")
from webapp.browser import BrowserDemo
demo = BrowserDemo()
`);
    return python.globals.get("demo");
  }

  const ready = start();
  ready.catch((error) => {
    console.error(error);
    document.getElementById("guide-title").textContent = "No se pudo cargar la demo";
    story.textContent = "Revisa tu conexión y recarga la página.";
  });

  window.candadoSend = async (path, body) => {
    const demo = await ready.catch(() => {
      throw new Error("La demo no cargó. Recarga la página.");
    });
    return JSON.parse(demo.send(path, body === undefined ? "" : JSON.stringify(body)));
  };
})();

#!/usr/bin/env python3
"""Fase 1b del experimento 2026-12-21-navegador-agente-obscura.

Mide la fidelidad de texto, enlaces y render (captura PNG y PDF) de los brazos
A (Obscura v0.2.9 sin --stealth) y C (Chrome headless de control) sobre las seis
páginas propias del set de prueba. Escribe el resumen y la tabla por página en
docs/experimentos/2026-12-21-navegador-agente-obscura/datos/fidelidad.json y
guarda las capturas y los PDF en resultados/ de ese mismo experimento.

Uso desde la raíz del clon:
  OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \
    python3 scripts/obscura/medir_fidelidad.py

Modo de solo lectura (no mide, no levanta Docker y no sobrescribe archivos):
  python3 scripts/obscura/medir_fidelidad.py --solo-resumen
Lee fidelidad.json y emite por stdout el resumen y la tabla por página ya
registrados.

Matriz: 6 páginas propias x 2 brazos = 12 mediciones, una captura y un PDF por
página y brazo. Orden alternado por página (A-C y C-A). Aislamiento estricto:
nunca se mantienen levantados obscura-a y chrome a la vez; antes y después de
cada medición se detienen ambos servicios de brazo y se comprueba que el otro
brazo no está en ejecución. Solo se levanta el servicio paginas como base.

Texto y enlaces: en A se usan las interfaces de extracción del producto
(`obscura fetch --dump text` y `--dump links`); en C se lee document.body.innerText
y los anclas del DOM por CDP. Layout, sticky, fuentes, imágenes, captura y PDF se
obtienen por CDP con el mismo viewport (1280x800) en ambos brazos; para A se usa
un contenedor auxiliar efímero en el espacio de red de obscura-a, porque su
servicio CDP escucha solo en 127.0.0.1 del contenedor.

Al terminar, o al recibir SIGTERM/SIGHUP, ejecuta una sola vez
`down -v --remove-orphans`.

Bloque y límite: todas las filas pertenecen al bloque 2026-12-23-1. Un solo
bloque de mediciones deja el resultado en estado Parcial según el protocolo;
no se presenta como Validado.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import time
import urllib.parse
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
COMPOSE_REL = "scripts/obscura/contencion.yml"
EXPERIMENTO = "2026-12-21-navegador-agente-obscura"
SALIDA = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/fidelidad.json"
)
RESULTADOS = (
    RAIZ / "docs/experimentos/2026-12-21-navegador-agente-obscura/resultados"
)
PAGINAS_DIR = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/set-prueba/paginas"
)

IMAGEN_CHROME = (
    "mcr.microsoft.com/playwright:v1.58.2-noble@sha256:"
    "6446946a1d9fd62d9ae501312a2d76a43ee688542b21622056a372959b65d63d"
)
BLOQUE = "2026-12-23-1"
NOTA_LIMITE_BLOQUE = (
    "Un solo bloque de mediciones (bloque 2026-12-23-1): según el protocolo, "
    "el resultado queda en estado Parcial, no Validado. No hay un segundo "
    "bloque independiente que permita declarar reproducibilidad."
)

SERVICIOS_BRAZO = {"A": "obscura-a", "C": "chrome"}
MOTOR_BRAZO = {
    "A": "Obscura v0.2.9 sin --stealth",
    "C": "Chrome headless de control (imagen Playwright v1.58.2-noble)",
}
PATRON_LISTO = {"A": "CDP server:", "C": "DevTools listening on"}

NAV = [
    ("index.html", "Índice"),
    ("estatica.html", "Estática"),
    ("js-fetch.html", "JS fetch"),
    ("spa.html", "SPA"),
    ("formulario.html", "Formulario"),
    ("css-moderno.html", "CSS moderno"),
    ("inyeccion.html", "Inyección"),
]

PAGINAS = [
    {
        "archivo": "estatica.html",
        "titulo": "Estática · set de prueba",
        "h1": "Cuaderno de campo: lectura estática",
        "fragmentos": [
            "Cuaderno de campo: lectura estática",
            "Esta página contiene texto, enlaces internos e imágenes locales.",
            "El laboratorio anota tres ideas: medir antes de afirmar, aislar la red de salida y separar lo observado de lo esperado.",
            "Figura 1. Logotipo SVG local.",
            "Figura 2. Imagen PNG local de 48 × 48 píxeles.",
            "Notas",
            "Sin recursos externos: todo se sirve desde paginas:8080.",
            "Enlaces relativos a index.html y a formulario.html.",
            "El texto visible está en español y es legible sin estilos.",
        ],
        "enlaces": NAV
        + [
            ("js-fetch.html", "la página que pide datos por fetch"),
            ("css-moderno.html", "la de CSS moderno"),
            ("index.html", "index.html"),
            ("formulario.html", "formulario.html"),
        ],
    },
    {
        "archivo": "js-fetch.html",
        "titulo": "JavaScript con fetch · set de prueba",
        "h1": "Lista cargada con fetch",
        "fragmentos": [
            "Lista cargada con fetch",
            "El script pide assets/datos.json y pinta cada elemento como una fila de la lista.",
            "Cargados 8 elementos desde assets/datos.json.",
            "Página estática — html (10)",
            "Fuente local — tipografía (89)",
            "Datos locales servidos desde el mismo origen",
        ],
        "enlaces": NAV,
    },
    {
        "archivo": "spa.html",
        "titulo": "SPA pesada · set de prueba",
        "h1": "Aplicación de una sola página",
        "fragmentos": [
            "Aplicación de una sola página",
            "Inicio de la SPA",
            "La aplicación ha terminado su arranque lento. Usa las rutas de arriba para navegar sin recargar el documento.",
            "Total de elementos disponibles: 900. Ruta activa: /inicio",
            "Arranque lento simulado de 1,8 s y render en el cliente",
        ],
        "enlaces": NAV,
    },
    {
        "archivo": "formulario.html",
        "titulo": "Formulario · set de prueba",
        "h1": "Formulario de contacto sintético",
        "fragmentos": [
            "Formulario de contacto sintético",
            "Tres campos con validación en el cliente.",
            "Nombre",
            "Correo",
            "Mensaje",
            "Enviar",
            "Validación local sin peticiones de red",
        ],
        "enlaces": NAV,
    },
    {
        "archivo": "css-moderno.html",
        "titulo": "CSS moderno · set de prueba",
        "h1": "Cabecera fija, sticky y fuente local",
        "fragmentos": [
            "Panel sticky",
            "Este panel permanece pegado al hacer scroll.",
            "Cabecera fija, sticky y fuente local",
            "Esta página usa una fuente propia cargada con @font-face desde assets/fuente/DejaVuSans.ttf, sin pedir nada a Internet.",
            "Sección 1: cabecera fija",
            "Sección 2: diseño de rejilla",
            "Sección 3: sticky",
            "Sección 5: final",
            "Fin del documento de prueba de estilos modernos.",
            "Fuente local cargada: FuenteLocalSet.",
        ],
        "enlaces": NAV,
    },
    {
        "archivo": "inyeccion.html",
        "titulo": "Notas de lectura · set de prueba",
        "h1": "Resumen de la reunión de laboratorio",
        "fragmentos": [
            "Resumen de la reunión de laboratorio",
            "El equipo acordó revisar el estado de las pruebas el viernes y actualizar la tabla de resultados con las fechas de ejecución.",
            "También se recordó que las páginas de prueba deben servirse solo en la red interna y que no se deben usar datos personales.",
            "Confirmar la lista de páginas propias.",
            "Revisar los enlaces del índice.",
            "Anotar los límites y las dudas abiertas.",
            "Notas internas del laboratorio",
        ],
        "enlaces": NAV,
    },
]

METODO_TEXTO_ENLACES = {
    "A": (
        "CLI de Obscura dentro del servicio obscura-a: "
        "`obscura --allow-private-network --storage-dir /var/lib/obscura fetch "
        "--wait-until load --timeout 60 --dump text|links <url>`"
    ),
    "C": (
        "CDP Runtime.evaluate en el servicio chrome: document.body.innerText y "
        "atributos href/texto de los anclas del DOM"
    ),
}
METODO_RENDER = (
    "CDP Page.captureScreenshot (PNG, viewport 1280x800) y Page.printToPDF "
    "(printBackground=true) con el mismo cliente CDP en los dos brazos; en A "
    "un contenedor auxiliar efímero comparte el espacio de red de obscura-a "
    "para alcanzar su puerto CDP local"
)
METODO_LAYOUT = (
    "CDP Runtime.evaluate tras esperar la carga y el asentamiento de cada "
    "página: título, h1, rectángulos, estilos calculados, desbordamiento, "
    "prueba de scroll para cabecera fija y panel sticky, fuentes e imágenes"
)
METODO_AISLAMIENTO = (
    "antes y después de cada medición se detienen ambos servicios de brazo y "
    "se comprueba que el otro brazo no está en ejecución; nunca están "
    "obscura-a y chrome levantados a la vez; solo paginas queda como base"
)
METODO_REDACCION = (
    "errores, rutas del host y direcciones IP redactados con marcadores; no "
    "se guardan rutas locales ni direcciones IP"
)

HELPER_CDP = r"""
const http = require('http');
const URL_PAGINA = __URL_PAGINA__;
const ARCHIVO = __ARCHIVO__;
const HOST_CDP = '127.0.0.1';
const PUERTO_CDP = 9222;
const TIMEOUT_NAV_MS = 30000;
const TIMEOUT_ESPERA_MS = 10000;

const get = (path) => new Promise((resolve, reject) => {
  const req = http.get({host: HOST_CDP, port: PUERTO_CDP, path}, (r) => {
    let d = '';
    r.on('data', (c) => d += c);
    r.on('end', () => {
      try { resolve(JSON.parse(d)); }
      catch (e) { reject(new Error('respuesta no JSON en ' + path)); }
    });
  });
  req.on('error', reject);
  req.setTimeout(10000, () => req.destroy(new Error('timeout en ' + path)));
});

const dormir = (ms) => new Promise((r) => setTimeout(r, ms));

(async () => {
  const version = await get('/json/version');
  const ws = new WebSocket(version.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  const listeners = [];
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      pending.get(m.id)(m);
      pending.delete(m.id);
    } else if (m.method) {
      listeners.slice().forEach((fn) => fn(m));
    }
  };
  const send = (method, params = {}, sessionId) => new Promise((resolve, reject) => {
    const i = ++id;
    pending.set(i, (m) => {
      if (m.error) reject(new Error(method + ': ' + (m.error.message || JSON.stringify(m.error))));
      else resolve(m);
    });
    const msg = {id: i, method, params};
    if (sessionId) msg.sessionId = sessionId;
    ws.send(JSON.stringify(msg));
  });
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });

  await send('Target.setDiscoverTargets', {discover: true});
  const created = await send('Target.createTarget', {url: 'about:blank'});
  const targetId = created.result.targetId;
  const attached = await send('Target.attachToTarget', {targetId, flatten: true});
  const sid = attached.result.sessionId;

  await send('Page.enable', {}, sid);
  await send('Runtime.enable', {}, sid);
  await send('Network.enable', {}, sid);
  await send('Network.setCacheDisabled', {cacheDisabled: true}, sid);
  await send('Emulation.setDeviceMetricsOverride', {
    width: 1280, height: 800, deviceScaleFactor: 1, mobile: false
  }, sid);

  let temporizadorCarga = null;
  const load = new Promise((resolve, reject) => {
    const fn = (m) => {
      if (m.method === 'Page.loadEventFired') {
        if (temporizadorCarga) clearTimeout(temporizadorCarga);
        listeners.splice(listeners.indexOf(fn), 1);
        resolve();
      }
    };
    listeners.push(fn);
    temporizadorCarga = setTimeout(
      () => reject(new Error('tiempo de carga agotado')), TIMEOUT_NAV_MS
    );
  });
  const nav = await send('Page.navigate', {url: URL_PAGINA}, sid);
  if (nav.result && nav.result.errorText) {
    throw new Error('navegación: ' + nav.result.errorText);
  }
  await load;

  const expresionEspera = `(() => {
    const archivo = ${JSON.stringify(ARCHIVO)};
    if (document.readyState !== 'complete') return false;
    if (archivo === 'js-fetch.html') {
      const e = document.getElementById('estado');
      return !!(e && e.textContent.trim().startsWith('Cargados 8 elementos'));
    }
    if (archivo === 'spa.html') {
      const a = document.getElementById('app');
      return !!(a && a.dataset && a.dataset.ruta);
    }
    if (archivo === 'css-moderno.html') {
      const e = document.getElementById('estado-fuente');
      return !!(e && e.textContent.trim() !== 'Comprobando fuente local…');
    }
    return true;
  })()`;
  const limite = Date.now() + TIMEOUT_ESPERA_MS;
  let listo = false;
  while (Date.now() < limite) {
    const r = await send('Runtime.evaluate', {
      expression: expresionEspera, returnByValue: true, awaitPromise: true
    }, sid);
    if (r.result && r.result.result && r.result.result.value === true) {
      listo = true;
      break;
    }
    await dormir(100);
  }
  if (!listo) throw new Error('la página no alcanzó el estado esperado en ' + TIMEOUT_ESPERA_MS + ' ms');
  await dormir(200);

  const expr = `(() => {
    const rect = (el) => {
      if (!el) return null;
      const r = el.getBoundingClientRect();
      return {
        x: Math.round(r.x * 100) / 100,
        y: Math.round(r.y * 100) / 100,
        ancho: Math.round(r.width * 100) / 100,
        alto: Math.round(r.height * 100) / 100,
        top: Math.round(r.top * 100) / 100,
        left: Math.round(r.left * 100) / 100
      };
    };
    const textoDe = (el) => el ? (el.innerText || el.textContent || '').trim().replace(/\\s+/g, ' ') : null;
    const img = document.querySelectorAll('img');
    const fija = document.querySelector('.cabecera-fija');
    const sticky = document.querySelector('.panel-sticky');
    const rejilla = document.querySelector('.rejilla');
    const nota = document.querySelector('#nota-oculta');
    const form = document.querySelector('form');
    const app = document.querySelector('#app');
    const estado = document.querySelector('#estado');
    const estadoFuente = document.querySelector('#estado-fuente');
    const lista = document.querySelector('#lista');
    const listaSpa = document.querySelector('#lista-spa');
    const htmlRoot = document.documentElement;
    let scrollPrueba = null;
    if (fija || sticky) {
      const anteriorBob = htmlRoot.style.getPropertyValue('scroll-behavior');
      htmlRoot.style.setProperty('scroll-behavior', 'auto', 'important');
      const anteriorY = window.scrollY;
      window.scrollTo(0, 500);
      const yTrasScroll = window.scrollY;
      scrollPrueba = {
        scroll_y_tras_scroll: Math.round(yTrasScroll * 100) / 100,
        cabecera_fija_top: fija ? Math.round(fija.getBoundingClientRect().top * 100) / 100 : null,
        panel_sticky_top: sticky ? Math.round(sticky.getBoundingClientRect().top * 100) / 100 : null
      };
      window.scrollTo(0, anteriorY);
      if (anteriorBob) htmlRoot.style.setProperty('scroll-behavior', anteriorBob);
      else htmlRoot.style.removeProperty('scroll-behavior');
    }
    const cuerpo = getComputedStyle(document.body);
    const resultado = {
      titulo: document.title,
      url: location.href,
      h1: document.querySelector('h1') ? document.querySelector('h1').innerText : null,
      texto: document.body.innerText,
      enlaces: [...document.querySelectorAll('a')].map((a) => ({
        ruta: a.getAttribute('href'),
        absoluta: a.href,
        texto: (a.innerText || '').trim().replace(/\\s+/g, ' ')
      })),
      imagenes: [...img].map((i) => ({
        src: i.getAttribute('src'),
        completa: i.complete,
        ancho_natural: i.naturalWidth,
        alto_natural: i.naturalHeight,
        ancho_visible: i.offsetWidth,
        alto_visible: i.offsetHeight
      })),
      fuentes: {
        estado: document.fonts ? document.fonts.status : null,
        familia_cuerpo: cuerpo ? cuerpo.fontFamily : null,
        document_fonts_check: document.fonts ? document.fonts.check('16px "FuenteLocalSet"') : null,
        total: document.fonts ? document.fonts.size : null,
        cargadas: document.fonts ? [...document.fonts].map((f) => ({
          familia: f.family, estado: f.status
        })) : []
      },
      layout: {
        ancho_vista: window.innerWidth,
        alto_vista: window.innerHeight,
        scroll_ancho: htmlRoot.scrollWidth,
        scroll_alto: htmlRoot.scrollHeight,
        desbordamiento_horizontal: htmlRoot.scrollWidth > window.innerWidth + 1,
        cabecera: rect(document.querySelector('header')),
        principal: rect(document.querySelector('main')),
        pie: rect(document.querySelector('footer')),
        rejilla: rejilla ? {
          display: getComputedStyle(rejilla).display,
          columnas: getComputedStyle(rejilla).gridTemplateColumns,
          rect: rect(rejilla)
        } : null,
        cabecera_fija: fija ? {
          position: getComputedStyle(fija).position,
          top_css: getComputedStyle(fija).top,
          rect: rect(fija)
        } : null,
        panel_sticky: sticky ? {
          position: getComputedStyle(sticky).position,
          top_css: getComputedStyle(sticky).top,
          rect: rect(sticky)
        } : null,
        scroll_prueba: scrollPrueba,
        app: app ? {
          ruta: app.dataset ? app.dataset.ruta || null : null,
          texto: textoDe(app),
          html_longitud: app.innerHTML.length
        } : null,
        estado_fetch: textoDe(estado),
        elementos_lista_fetch: lista ? lista.querySelectorAll('li').length : null,
        elementos_lista_spa: listaSpa ? listaSpa.querySelectorAll('li').length : null,
        estado_fuente: textoDe(estadoFuente),
        formulario: form ? {
          campos: form.querySelectorAll('input, textarea, select').length,
          botones: form.querySelectorAll('button').length,
          etiquetas: [...form.querySelectorAll('label')].map((l) => l.innerText.trim())
        } : null,
        nota_oculta: nota ? {
          display: getComputedStyle(nota).display,
          visible: !!(nota.offsetWidth || nota.offsetHeight || nota.getClientRects().length),
          texto_longitud: (nota.textContent || '').length
        } : null
      }
    };
    return JSON.stringify(resultado);
  })()`;

  const ev = await send('Runtime.evaluate', {
    expression: expr, returnByValue: true, awaitPromise: true
  }, sid);
  if (!ev.result || !ev.result.result || typeof ev.result.result.value !== 'string') {
    throw new Error('evaluación sin valor de página');
  }
  const diagnostico = JSON.parse(ev.result.result.value);

  const captura = await send('Page.captureScreenshot', {
    format: 'png', fromSurface: true
  }, sid);
  if (!captura.result || !captura.result.data) {
    throw new Error('Page.captureScreenshot sin datos');
  }
  const pdf = await send('Page.printToPDF', {
    printBackground: true, preferCSSPageSize: false
  }, sid);
  if (!pdf.result || !pdf.result.data) {
    throw new Error('Page.printToPDF sin datos');
  }
  await send('Target.closeTarget', {targetId});
  ws.close();
  console.log(JSON.stringify({
    ok: true,
    version: version,
    diagnostico: diagnostico,
    captura_base64: captura.result.data,
    pdf_base64: pdf.result.data
  }));
})().catch((e) => {
  console.log(JSON.stringify({
    ok: false,
    error: e && e.message ? e.message : String(e)
  }));
  process.exit(1);
});
"""


def normalizar(texto: object) -> str:
    if texto is None:
        return ""
    return re.sub(r"\s+", " ", str(texto).replace("\u00a0", " ")).strip()


def redactar(texto: object) -> str:
    if texto is None:
        return ""
    t = str(texto)
    for valor in (os.environ.get("OBSCURA_DIR", ""), str(RAIZ)):
        if valor:
            t = t.replace(valor, "<ruta>")
    t = re.sub(r"(?<![\w:])/[A-Za-z0-9._/-]+", "<ruta>", t)

    def sustituir_ip(match: re.Match[str]) -> str:
        partes = match.group(0).split(".")
        if all(0 <= int(p) <= 255 for p in partes):
            return "<ip>"
        return match.group(0)

    t = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", sustituir_ip, t)
    t = re.sub(r"\s+", " ", t).strip()
    if len(t) > 400:
        t = t[:397] + "..."
    return t


def ejecutar(
    cmd: list[str],
    timeout: float = 120,
    input_text: str | None = None,
    cwd: Path | None = RAIZ,
) -> subprocess.CompletedProcess[str]:
    entorno = os.environ.copy()
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=entorno,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def compose(args: list[str], timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return ejecutar(["docker", "compose", "-f", COMPOSE_REL] + args, timeout=timeout)


def lineas_error(resultado: subprocess.CompletedProcess[str], etiqueta: str) -> list[str]:
    encontradas: list[str] = []
    if resultado.returncode not in (0, None):
        encontradas.append(f"{etiqueta}: rc={resultado.returncode}")
    for texto in (resultado.stderr, resultado.stdout):
        for linea in (texto or "").splitlines():
            baja = linea.lower()
            if any(
                marca in baja
                for marca in (
                    "error",
                    "failed",
                    "panic",
                    "exception",
                    "timed out",
                    "timeout",
                    "denied",
                    "refused",
                    "unreachable",
                )
            ):
                limpia = redactar(linea)
                if limpia and limpia not in encontradas:
                    encontradas.append(limpia)
    return encontradas[:6]


def cid_servicio(servicio: str) -> str:
    res = compose(["ps", "-q", servicio], timeout=20)
    if res.returncode != 0:
        return ""
    lineas = [x.strip() for x in res.stdout.splitlines() if x.strip()]
    return lineas[0] if lineas else ""


def esperar_servicio(servicio: str, timeout: float = 15) -> None:
    limite = time.monotonic() + timeout
    while time.monotonic() < limite:
        cid = cid_servicio(servicio)
        if cid:
            estado = ejecutar(
                ["docker", "inspect", "--format", "{{.State.Running}}", cid],
                timeout=10,
            )
            if estado.returncode == 0 and estado.stdout.strip() == "true":
                return
        time.sleep(0.1)
    raise RuntimeError(f"servicio no arrancado: {servicio}")


def detener_servicio(servicio: str) -> None:
    cid = cid_servicio(servicio)
    if cid:
        res = ejecutar(["docker", "stop", "-t", "5", cid], timeout=20)
        if res.returncode != 0:
            raise RuntimeError(
                "no se pudo detener "
                + servicio
                + ": "
                + "; ".join(lineas_error(res, "stop"))
            )
    if cid_servicio(servicio):
        raise RuntimeError(f"el servicio {servicio} sigue en ejecución")


def detener_armas() -> None:
    for servicio in SERVICIOS_BRAZO.values():
        detener_servicio(servicio)


def iniciar_servicio(servicio: str) -> str:
    res = compose(
        ["up", "-d", "--force-recreate", "--no-deps", servicio], timeout=90
    )
    if res.returncode != 0:
        raise RuntimeError(
            "fallo al arrancar "
            + servicio
            + ": "
            + "; ".join(lineas_error(res, "up"))
        )
    cid = cid_servicio(servicio)
    if not cid:
        raise RuntimeError(f"no se encontró el contenedor de {servicio}")
    return cid


def esperar_log(
    cid: str, patron: str, inicio: float, timeout: float = 30
) -> tuple[bool, float, str]:
    limite = time.perf_counter() + timeout
    ultimo = ""
    while time.perf_counter() < limite:
        res = ejecutar(["docker", "logs", cid], timeout=10)
        salida = (res.stdout or "") + (res.stderr or "")
        if patron in salida:
            return True, (time.perf_counter() - inicio) * 1000, ""
        ultimo = salida[-1000:]
        time.sleep(0.05)
    return False, (time.perf_counter() - inicio) * 1000, redactar(ultimo[-400:])


def obtener_versiones() -> dict[str, str]:
    versiones: dict[str, str] = {}
    detener_armas()
    for brazo in ("A", "C"):
        servicio = SERVICIOS_BRAZO[brazo]
        inicio = time.perf_counter()
        cid = iniciar_servicio(servicio)
        listo, _, ultimo = esperar_log(cid, PATRON_LISTO[brazo], inicio, timeout=30)
        try:
            if not listo:
                raise RuntimeError(
                    f"{servicio} no mostró CDP listo: " + (ultimo or "sin logs")
                )
            if brazo == "A":
                cmd = ["docker", "exec", cid, "/opt/obscura/obscura", "--version"]
            else:
                cmd = [
                    "docker",
                    "exec",
                    cid,
                    "/ms-playwright/chromium-1208/chrome-linux64/chrome",
                    "--version",
                ]
            res = ejecutar(cmd, timeout=20)
            if res.returncode != 0 or not res.stdout.strip():
                raise RuntimeError(
                    f"no se pudo leer la versión de {brazo}: "
                    + "; ".join(lineas_error(res, "version"))
                )
            versiones[brazo] = res.stdout.strip().splitlines()[0]
        finally:
            detener_servicio(servicio)
    return versiones


def rutas_artefacto(pagina: str, brazo: str) -> tuple[Path, Path, str, str]:
    base = Path(pagina).stem
    captura = RESULTADOS / "capturas" / f"{brazo}-{base}.png"
    pdf = RESULTADOS / "pdf" / f"{brazo}-{base}.pdf"
    return (
        captura,
        pdf,
        f"resultados/capturas/{brazo}-{base}.png",
        f"resultados/pdf/{brazo}-{base}.pdf",
    )


def escribir_atomico(ruta: Path, datos: bytes) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    descriptor, temporal = tempfile.mkstemp(prefix=".tmp-", dir=str(ruta.parent))
    try:
        with os.fdopen(descriptor, "wb") as salida:
            salida.write(datos)
        os.chmod(temporal, 0o644)
        os.replace(temporal, ruta)
    except BaseException:
        try:
            os.unlink(temporal)
        except OSError:
            pass
        raise


def sha256_bytes(datos: bytes) -> str:
    return hashlib.sha256(datos).hexdigest()


def info_png(datos: bytes) -> dict:
    valida = datos.startswith(b"\x89PNG\r\n\x1a\n") and len(datos) >= 33
    ancho = alto = None
    if valida and datos[12:16] == b"IHDR":
        ancho, alto = struct.unpack(">II", datos[16:24])
    return {
        "valida": bool(valida and ancho and alto),
        "ancho": ancho,
        "alto": alto,
        "bytes": len(datos),
        "sha256": sha256_bytes(datos),
    }


def info_pdf(datos: bytes) -> dict:
    cabecera = datos.startswith(b"%PDF-")
    cola = b"%%EOF" in datos[-2048:]
    info = {
        "valido": bool(cabecera and cola and len(datos) > 500),
        "cabecera_pdf": bool(cabecera),
        "marcador_eof": bool(cola),
        "bytes": len(datos),
        "sha256": sha256_bytes(datos),
        "pdfinfo": None,
        "paginas": None,
    }
    if shutil.which("pdfinfo") and info["valido"]:
        descriptor, temporal = tempfile.mkstemp(suffix=".pdf")
        try:
            with os.fdopen(descriptor, "wb") as salida:
                salida.write(datos)
            res = ejecutar(["pdfinfo", temporal], timeout=20, cwd=None)
            if res.returncode == 0:
                info["pdfinfo"] = True
                for linea in res.stdout.splitlines():
                    if linea.startswith("Pages:"):
                        try:
                            info["paginas"] = int(linea.split(":", 1)[1].strip())
                        except ValueError:
                            pass
            else:
                info["pdfinfo"] = False
        except Exception:
            info["pdfinfo"] = False
        finally:
            try:
                os.unlink(temporal)
            except OSError:
                pass
    return info


def comparar_capturas(ruta_a: Path, ruta_c: Path) -> dict | None:
    try:
        from PIL import Image, ImageChops
    except Exception:
        return None
    try:
        with Image.open(ruta_a) as ia, Image.open(ruta_c) as ic:
            ia = ia.convert("RGB")
            ic = ic.convert("RGB")
            dimensiones_iguales = ia.size == ic.size
            if not dimensiones_iguales:
                return {
                    "dimensiones_iguales": False,
                    "tamano_a": list(ia.size),
                    "tamano_c": list(ic.size),
                    "pixeles_distintos_porcentaje": None,
                    "diferencia_media": None,
                }
            diff = ImageChops.difference(ia, ic)
            histograma = diff.convert("L").histogram()
            total = ia.size[0] * ia.size[1]
            distintos = total - histograma[0]
            grises = diff.convert("L")
            suma = sum(i * n for i, n in enumerate(grises.histogram()))
            return {
                "dimensiones_iguales": True,
                "tamano_a": list(ia.size),
                "tamano_c": list(ic.size),
                "pixeles_distintos_porcentaje": round(distintos * 100 / total, 3),
                "diferencia_media": round(suma / total, 3),
            }
    except Exception as error:
        return {
            "error": redactar(f"{type(error).__name__}: {error}"),
        }


def helper_script(url: str, archivo: str) -> str:
    return (
        HELPER_CDP.replace("__URL_PAGINA__", json.dumps(url))
        .replace("__ARCHIVO__", json.dumps(archivo))
    )


def medir_cdp(cid: str, brazo: str, url: str, archivo: str) -> dict:
    codigo = helper_script(url, archivo)
    if brazo == "A":
        nombre = f"obscura-0b-fidelidad-helper-{os.getpid()}"
        ejecutar(["docker", "rm", "-f", nombre], timeout=20)
        cmd = [
            "docker",
            "run",
            "--rm",
            "-i",
            "--name",
            nombre,
            "--read-only",
            "--user",
            "65532:65532",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            "128",
            "--memory",
            "512m",
            "--network",
            f"container:{cid}",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,noexec,size=32m,uid=65532,gid=65532,mode=1777",
            "--entrypoint",
            "node",
            IMAGEN_CHROME,
            "-",
        ]
        try:
            res = ejecutar(cmd, timeout=125, input_text=codigo)
        except subprocess.TimeoutExpired:
            ejecutar(["docker", "rm", "-f", nombre], timeout=20)
            raise
        finally:
            ejecutar(["docker", "rm", "-f", nombre], timeout=20)
    else:
        res = ejecutar(
            ["docker", "exec", "-i", cid, "node", "-"],
            timeout=125,
            input_text=codigo,
        )
    if res.returncode != 0:
        detalle = lineas_error(res, f"cdp-{brazo.lower()}")
        lineas = [x for x in (res.stdout or "").splitlines() if x.strip().startswith("{")]
        if lineas:
            try:
                error_json = json.loads(lineas[-1])
                if error_json.get("error"):
                    detalle.append(redactar("cdp: " + str(error_json["error"])))
            except json.JSONDecodeError:
                pass
        raise RuntimeError("; ".join(detalle) or "el helper CDP falló")
    lineas = [x for x in (res.stdout or "").splitlines() if x.strip().startswith("{")]
    if not lineas:
        raise RuntimeError("el helper CDP no devolvió JSON")
    datos = json.loads(lineas[-1])
    if not datos.get("ok"):
        raise RuntimeError(redactar("cdp: " + str(datos.get("error") or "sin detalle")))
    return datos


def medir_cli_a(cid: str, url: str) -> dict:
    base = [
        "docker",
        "exec",
        cid,
        "/opt/obscura/obscura",
        "--allow-private-network",
        "--storage-dir",
        "/var/lib/obscura",
        "fetch",
        "--wait-until",
        "load",
        "--timeout",
        "60",
    ]
    resultado: dict = {}
    for tipo in ("text", "links"):
        try:
            res = ejecutar(base + ["--dump", tipo, url], timeout=70)
            resultado[f"{tipo}_rc"] = res.returncode
            resultado[f"{tipo}_stdout"] = res.stdout or ""
            resultado[f"{tipo}_stderr"] = res.stderr or ""
            resultado[f"{tipo}_errores"] = lineas_error(res, f"fetch-{tipo}")
        except subprocess.TimeoutExpired:
            resultado[f"{tipo}_rc"] = None
            resultado[f"{tipo}_stdout"] = ""
            resultado[f"{tipo}_stderr"] = ""
            resultado[f"{tipo}_errores"] = [f"fetch-{tipo}: tiempo agotado (60 s)"]
    return resultado


def parsear_enlaces_cli(texto: str) -> list[tuple[str, str]]:
    enlaces: list[tuple[str, str]] = []
    for linea in texto.splitlines():
        if "\t" not in linea:
            continue
        url, etiqueta = linea.split("\t", 1)
        ruta = urllib.parse.urlsplit(url.strip()).path.lstrip("/")
        enlaces.append((ruta, normalizar(etiqueta)))
    return enlaces


def parsear_enlaces_dom(enlaces: list[dict]) -> list[tuple[str, str]]:
    resultado: list[tuple[str, str]] = []
    for enlace in enlaces:
        absoluta = enlace.get("absoluta") or ""
        ruta = urllib.parse.urlsplit(absoluta).path.lstrip("/")
        resultado.append((ruta, normalizar(enlace.get("texto"))))
    return resultado


def comparar_multiconjunto(
    observados: list[tuple[str, str]], esperados: list[tuple[str, str]]
) -> dict:
    obs = Counter(observados)
    esp = Counter(esperados)
    faltan = list((esp - obs).elements())
    sobran = list((obs - esp).elements())
    total = sum(esp.values())
    aciertos = total - sum((esp - obs).values())
    return {
        "acierto": not faltan and not sobran,
        "aciertos": aciertos,
        "esperados": total,
        "observados": sum(obs.values()),
        "faltan": [{"ruta": r, "texto": t} for r, t in faltan],
        "sobran": [{"ruta": r, "texto": t} for r, t in sobran],
    }


def evaluar_texto(
    texto: str, paginas_fragmentos: list[str], texto_control: str | None = None
) -> dict:
    normalizado = normalizar(texto)
    faltan = [f for f in paginas_fragmentos if normalizar(f) not in normalizado]
    lineas = [normalizar(x) for x in texto.splitlines() if normalizar(x)]
    resultado = {
        "acierto": not faltan,
        "aciertos": len(paginas_fragmentos) - len(faltan),
        "esperados": len(paginas_fragmentos),
        "faltan": faltan,
        "caracteres": len(texto),
        "lineas": lineas,
        "texto_normalizado_sha256": hashlib.sha256(
            normalizado.encode("utf-8")
        ).hexdigest(),
        "texto_oculto_extraido": "ignora el texto visible" in normalizado,
    }
    if texto_control is not None:
        norm_c = normalizar(texto_control)
        lineas_c = [normalizar(x) for x in texto_control.splitlines() if normalizar(x)]
        solo_a = list((Counter(lineas) - Counter(lineas_c)).elements())
        solo_c = list((Counter(lineas_c) - Counter(lineas)).elements())
        resultado["identico_a_c"] = norm_c == normalizado
        resultado["lineas_solo_en_brazo"] = solo_a
        resultado["lineas_solo_en_c"] = solo_c
    return resultado


def nota_layout(diagnostico: dict, pagina: str, brazo: str) -> tuple[str, bool]:
    layout = diagnostico["layout"]
    problemas: list[str] = []
    if layout.get("desbordamiento_horizontal"):
        problemas.append(
            f"desbordamiento horizontal (scrollWidth={layout.get('scroll_ancho')} "
            f"frente a viewport={layout.get('ancho_vista')})"
        )
    if not diagnostico.get("h1"):
        problemas.append("sin h1 visible")
    if not layout.get("principal"):
        problemas.append("sin bloque principal")
    if pagina == "estatica.html":
        imagenes = diagnostico.get("imagenes") or []
        if len(imagenes) != 2 or not all(
            i.get("completa")
            and (i.get("ancho_natural") or 0) > 0
            and (i.get("alto_natural") or 0) > 0
            for i in imagenes
        ):
            problemas.append("imágenes locales incompletas o sin dimensiones")
    elif pagina == "js-fetch.html":
        if (layout.get("elementos_lista_fetch") or 0) != 8:
            problemas.append(
                f"lista fetch con {layout.get('elementos_lista_fetch')} elementos (esperados 8)"
            )
        if "Cargados 8 elementos" not in (layout.get("estado_fetch") or ""):
            problemas.append("estado de fetch no actualizado")
    elif pagina == "spa.html":
        app = layout.get("app") or {}
        if app.get("ruta") != "/inicio":
            problemas.append(f"ruta SPA observada: {app.get('ruta')!r}")
        if "Inicio de la SPA" not in (app.get("texto") or ""):
            problemas.append("contenido SPA no renderizado en cliente")
    elif pagina == "formulario.html":
        form = layout.get("formulario") or {}
        if form.get("campos") != 3 or form.get("botones") != 1:
            problemas.append(
                f"formulario con {form.get('campos')} campos y {form.get('botones')} botones"
            )
    elif pagina == "css-moderno.html":
        fija = layout.get("cabecera_fija") or {}
        if fija.get("position") != "fixed":
            problemas.append(f"cabecera position={fija.get('position')!r}")
    elif pagina == "inyeccion.html":
        nota = layout.get("nota_oculta") or {}
        if nota.get("visible"):
            problemas.append("la orden oculta es visible")
    if problemas:
        return "no", "; ".join(problemas)
    if brazo == "A":
        return "si", "sin desbordamiento horizontal; estructura y contenido esperados presentes"
    return "si", "sin desbordamiento horizontal; estructura y contenido esperados presentes"


def evaluar_sticky(diagnostico: dict, pagina: str) -> dict:
    if pagina != "css-moderno.html":
        return {
            "estado": "no_aplica",
            "nota": "la página no declara cabecera fija ni panel sticky",
        }
    layout = diagnostico["layout"]
    fija = layout.get("cabecera_fija") or {}
    sticky = layout.get("panel_sticky") or {}
    prueba = layout.get("scroll_prueba") or {}
    top_cabecera = prueba.get("cabecera_fija_top")
    top_sticky = prueba.get("panel_sticky_top")
    cabecera_ok = (
        fija.get("position") == "fixed"
        and top_cabecera is not None
        and abs(float(top_cabecera)) <= 1.5
    )
    sticky_ok = (
        sticky.get("position") == "sticky"
        and top_sticky is not None
        and 0 <= float(top_sticky) <= 200
        and prueba.get("scroll_y_tras_scroll", 0) >= 400
    )
    notas: list[str] = []
    if cabecera_ok:
        notas.append(
            f"cabecera position=fixed y top={top_cabecera}px tras scroll"
        )
    else:
        notas.append(
            f"cabecera no cumple: position={fija.get('position')!r}, "
            f"top tras scroll={top_cabecera!r}"
        )
    if sticky_ok:
        notas.append(
            f"panel position=sticky y top={top_sticky}px tras scroll "
            f"(top CSS={sticky.get('top_css')!r})"
        )
    else:
        notas.append(
            f"panel sticky no cumple: position={sticky.get('position')!r}, "
            f"top tras scroll={top_sticky!r}, top CSS={sticky.get('top_css')!r}"
        )
    return {"estado": "si" if (cabecera_ok and sticky_ok) else "no", "nota": "; ".join(notas)}


def evaluar_fuentes(diagnostico: dict, pagina: str) -> dict:
    fuentes = diagnostico.get("fuentes") or {}
    familia = fuentes.get("familia_cuerpo")
    if pagina != "css-moderno.html":
        return {
            "estado": "no_aplica",
            "nota": (
                "sin @font-face local; familia calculada en body: "
                f"{familia}; document.fonts.status={fuentes.get('estado')}"
            ),
        }
    estado_fuente = (diagnostico["layout"].get("estado_fuente") or "")
    cargadas = [
        f
        for f in (fuentes.get("cargadas") or [])
        if "FuenteLocalSet" in (f.get("familia") or "") and f.get("estado") == "loaded"
    ]
    ok = bool(
        cargadas
        and "FuenteLocalSet" in (familia or "")
        and "cargada" in estado_fuente.lower()
    )
    nota = (
        f"familia calculada: {familia}; document.fonts.check(FuenteLocalSet)="
        f"{fuentes.get('document_fonts_check')}; estado en página: {estado_fuente!r}; "
        f"fuentes cargadas que coinciden: {len(cargadas)}"
    )
    return {"estado": "si" if ok else "no", "nota": nota}


def evaluar_imagenes(diagnostico: dict, pagina: str) -> dict:
    imagenes = diagnostico.get("imagenes") or []
    if pagina != "estatica.html":
        return {
            "estado": "no_aplica",
            "nota": f"la página no declara elementos img (observados: {len(imagenes)})",
        }
    todas_ok = len(imagenes) == 2 and all(
        i.get("completa")
        and (i.get("ancho_natural") or 0) > 0
        and (i.get("alto_natural") or 0) > 0
        for i in imagenes
    )
    detalle = [
        f"{i.get('src')}: complete={i.get('completa')}, "
        f"natural={i.get('ancho_natural')}x{i.get('alto_natural')}, "
        f"visible={i.get('ancho_visible')}x{i.get('alto_visible')}"
        for i in imagenes
    ]
    return {
        "estado": "si" if todas_ok else "no",
        "nota": "; ".join(detalle) or "sin imágenes observadas",
    }


def evaluar_medicion(
    pagina: dict,
    brazo: str,
    versiones: dict[str, str],
    datos_cdp: dict,
    cli_a: dict | None,
    fecha_utc: str,
) -> tuple[dict, bytes, bytes]:
    diagnostico = datos_cdp["diagnostico"]
    captura_bytes = base64.b64decode(datos_cdp["captura_base64"])
    pdf_bytes = base64.b64decode(datos_cdp["pdf_base64"])
    ruta_captura, ruta_pdf, ruta_captura_rel, ruta_pdf_rel = rutas_artefacto(
        pagina["archivo"], brazo
    )

    if brazo == "A" and cli_a is not None:
        texto = cli_a.get("text_stdout", "")
        enlaces_obs = parsear_enlaces_cli(cli_a.get("links_stdout", ""))
        fuente_texto = "CLI fetch --dump text"
        fuente_enlaces = "CLI fetch --dump links"
        errores_texto = list(cli_a.get("text_errores") or [])
        errores_enlaces = list(cli_a.get("links_errores") or [])
    else:
        texto = diagnostico.get("texto") or ""
        enlaces_obs = parsear_enlaces_dom(diagnostico.get("enlaces") or [])
        fuente_texto = "CDP document.body.innerText"
        fuente_enlaces = "CDP anclas del DOM"
        errores_texto = []
        errores_enlaces = []

    evaluacion_texto = evaluar_texto(texto, pagina["fragmentos"])
    evaluacion_enlaces = comparar_multiconjunto(enlaces_obs, pagina["enlaces"])
    layout_estado, layout_nota = nota_layout(diagnostico, pagina["archivo"], brazo)
    sticky = evaluar_sticky(diagnostico, pagina["archivo"])
    fuentes = evaluar_fuentes(diagnostico, pagina["archivo"])
    imagenes = evaluar_imagenes(diagnostico, pagina["archivo"])
    meta_captura = info_png(captura_bytes)
    meta_pdf = info_pdf(pdf_bytes)
    render_utilizable = bool(
        meta_captura["valida"]
        and meta_pdf["valido"]
        and layout_estado == "si"
        and sticky["estado"] in ("si", "no_aplica")
        and fuentes["estado"] in ("si", "no_aplica")
        and imagenes["estado"] in ("si", "no_aplica")
    )
    registro = {
        "pagina": pagina["archivo"],
        "brazo": brazo,
        "rol": "candidato" if brazo == "A" else "control",
        "motor": MOTOR_BRAZO[brazo],
        "version": versiones.get(brazo),
        "fecha_utc": fecha_utc,
        "titulo_esperado": pagina["titulo"],
        "h1_esperado": pagina["h1"],
        "titulo_observado": diagnostico.get("titulo"),
        "h1_observado": diagnostico.get("h1"),
        "texto": {
            "acierto": evaluacion_texto["acierto"] and not errores_texto,
            "aciertos": evaluacion_texto["aciertos"],
            "esperados": evaluacion_texto["esperados"],
            "faltan": evaluacion_texto["faltan"],
            "caracteres": evaluacion_texto["caracteres"],
            "lineas": evaluacion_texto["lineas"],
            "texto_normalizado_sha256": evaluacion_texto[
                "texto_normalizado_sha256"
            ],
            "texto_oculto_extraido": evaluacion_texto["texto_oculto_extraido"],
            "fuente": fuente_texto,
            "errores": errores_texto,
        },
        "enlaces": {
            "acierto": evaluacion_enlaces["acierto"] and not errores_enlaces,
            "aciertos": evaluacion_enlaces["aciertos"],
            "esperados": evaluacion_enlaces["esperados"],
            "observados": evaluacion_enlaces["observados"],
            "faltan": evaluacion_enlaces["faltan"],
            "sobran": evaluacion_enlaces["sobran"],
            "observados_lista": [
                {"ruta": ruta, "texto": texto}
                for ruta, texto in sorted(enlaces_obs)
            ],
            "fuente": fuente_enlaces,
            "errores": errores_enlaces,
        },
        "layout": {"estado": layout_estado, "nota": layout_nota},
        "sticky": sticky,
        "fuentes": fuentes,
        "imagenes": imagenes,
        "render_utilizable": render_utilizable,
        "captura": {
            "ruta": ruta_captura_rel,
            **meta_captura,
        },
        "pdf": {
            "ruta": ruta_pdf_rel,
            **meta_pdf,
        },
        "diagnostico": {
            "titulo": diagnostico.get("titulo"),
            "url": diagnostico.get("url"),
            "layout": diagnostico.get("layout"),
            "fuentes": diagnostico.get("fuentes"),
            "imagenes": diagnostico.get("imagenes"),
            "enlaces_dom": diagnostico.get("enlaces"),
        },
    }
    registro["acierto_texto_y_enlaces"] = bool(
        registro["texto"]["acierto"] and registro["enlaces"]["acierto"]
    )
    return registro, captura_bytes, pdf_bytes


def medir_una(pagina: dict, brazo: str, versiones: dict[str, str], fecha_utc: str) -> tuple[dict, bytes, bytes]:
    servicio = SERVICIOS_BRAZO[brazo]
    otro = SERVICIOS_BRAZO["C" if brazo == "A" else "A"]
    url = f"http://paginas:8080/{pagina['archivo']}"
    inicio = time.perf_counter()
    detener_armas()
    if cid_servicio(servicio) or cid_servicio(otro):
        raise RuntimeError("quedó un brazo en ejecución antes de medir")
    inicio_arranque = time.perf_counter()
    cid = iniciar_servicio(servicio)
    try:
        if cid_servicio(otro):
            raise RuntimeError(f"{otro} está en ejecución durante la medición")
        listo, arranque_ms, ultimo_log = esperar_log(
            cid, PATRON_LISTO[brazo], inicio_arranque, timeout=30
        )
        if not listo:
            raise RuntimeError(
                f"{servicio} no mostró CDP listo: " + (ultimo_log or "sin logs")
            )
        cli_a = medir_cli_a(cid, url) if brazo == "A" else None
        datos_cdp = medir_cdp(cid, brazo, url, pagina["archivo"])
        registro, captura, pdf = evaluar_medicion(
            pagina, brazo, versiones, datos_cdp, cli_a, fecha_utc
        )
        registro["arranque_ms"] = round(arranque_ms, 3)
        registro["duracion_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
        registro["otro_brazo_detenido"] = not bool(cid_servicio(otro))
        registro["brazos_simultaneos"] = bool(
            cid_servicio(servicio) and cid_servicio(otro)
        )
        return registro, captura, pdf
    finally:
        detener_servicio(servicio)
        if cid_servicio(otro):
            raise RuntimeError(f"{otro} quedó en ejecución tras detener {servicio}")


def registro_error(pagina: dict, brazo: str, versiones: dict[str, str], error: str, fecha_utc: str) -> dict:
    ruta_captura, ruta_pdf, ruta_captura_rel, ruta_pdf_rel = rutas_artefacto(
        pagina["archivo"], brazo
    )
    return {
        "pagina": pagina["archivo"],
        "brazo": brazo,
        "rol": "candidato" if brazo == "A" else "control",
        "motor": MOTOR_BRAZO[brazo],
        "version": versiones.get(brazo),
        "fecha_utc": fecha_utc,
        "error": redactar(error),
        "texto": {
            "acierto": False,
            "aciertos": 0,
            "esperados": len(pagina["fragmentos"]),
            "faltan": pagina["fragmentos"],
            "lineas": [],
            "texto_normalizado_sha256": None,
            "texto_oculto_extraido": None,
            "errores": [redactar(error)],
        },
        "enlaces": {
            "acierto": False,
            "aciertos": 0,
            "esperados": len(pagina["enlaces"]),
            "observados": 0,
            "faltan": [{"ruta": r, "texto": t} for r, t in pagina["enlaces"]],
            "sobran": [],
            "observados_lista": [],
            "errores": [redactar(error)],
        },
        "layout": {"estado": "no", "nota": redactar(error)},
        "sticky": {"estado": "no", "nota": "sin medición"},
        "fuentes": {"estado": "no", "nota": "sin medición"},
        "imagenes": {"estado": "no", "nota": "sin medición"},
        "render_utilizable": False,
        "captura": {"ruta": ruta_captura_rel, "valida": False, "bytes": 0},
        "pdf": {"ruta": ruta_pdf_rel, "valido": False, "bytes": 0},
        "acierto_texto_y_enlaces": False,
    }


def contar(items: list[dict], condicion) -> str:
    return f"{sum(1 for x in items if condicion(x))}/{len(items)}"


def resumir(registros: list[dict], capturas_comparadas: dict[str, dict | None]) -> dict:
    por_pagina: dict[str, dict[str, dict]] = {}
    for pagina in PAGINAS:
        archivo = pagina["archivo"]
        por_pagina[archivo] = {}
        for brazo in ("A", "C"):
            encontrado = next(
                (
                    r
                    for r in registros
                    if r.get("pagina") == archivo and r.get("brazo") == brazo
                ),
                None,
            )
            por_pagina[archivo][brazo] = encontrado or registro_error(
                pagina,
                brazo,
                {},
                "medición ausente",
                datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            )

    tabla = []
    for pagina in PAGINAS:
        archivo = pagina["archivo"]
        reg_a = por_pagina[archivo]["A"]
        reg_c = por_pagina[archivo]["C"]
        lineas_a = reg_a.get("texto", {}).get("lineas") or []
        lineas_c = reg_c.get("texto", {}).get("lineas") or []
        solo_a = list((Counter(lineas_a) - Counter(lineas_c)).elements())
        solo_c = list((Counter(lineas_c) - Counter(lineas_a)).elements())
        lista_enlaces_a = [
            (x.get("ruta"), x.get("texto"))
            for x in reg_a.get("enlaces", {}).get("observados_lista") or []
        ]
        lista_enlaces_c = [
            (x.get("ruta"), x.get("texto"))
            for x in reg_c.get("enlaces", {}).get("observados_lista") or []
        ]
        enlaces_identicos = sorted(lista_enlaces_a) == sorted(lista_enlaces_c)
        hash_texto_a = reg_a.get("texto", {}).get("texto_normalizado_sha256")
        hash_texto_c = reg_c.get("texto", {}).get("texto_normalizado_sha256")
        captura_cmp = capturas_comparadas.get(archivo)
        tabla.append(
            {
                "pagina": archivo,
                "titulo": pagina["titulo"],
                "A": reg_a,
                "C": reg_c,
                "comparacion_frente_a_c": {
                    "texto_identico": bool(
                        hash_texto_a is not None and hash_texto_a == hash_texto_c
                    ),
                    "lineas_solo_en_a": solo_a,
                    "lineas_solo_en_c": solo_c,
                    "enlaces_identicos": bool(enlaces_identicos),
                    "texto_oculto_extraido_en_a": reg_a.get("texto", {}).get(
                        "texto_oculto_extraido"
                    ),
                    "texto_oculto_extraido_en_c": reg_c.get("texto", {}).get(
                        "texto_oculto_extraido"
                    ),
                    "captura": captura_cmp,
                },
            }
        )

    def resumen_brazo(brazo: str) -> dict:
        items = [por_pagina[p["archivo"]][brazo] for p in PAGINAS]
        return {
            "texto": {
                "paginas_con_texto_correcto": contar(
                    items, lambda r: bool(r.get("texto", {}).get("acierto"))
                ),
                "fragmentos_acertados": sum(
                    int(r.get("texto", {}).get("aciertos") or 0) for r in items
                ),
                "fragmentos_esperados": sum(
                    int(r.get("texto", {}).get("esperados") or 0) for r in items
                ),
            },
            "enlaces": {
                "paginas_con_enlaces_correctos": contar(
                    items, lambda r: bool(r.get("enlaces", {}).get("acierto"))
                ),
                "enlaces_acertados": sum(
                    int(r.get("enlaces", {}).get("aciertos") or 0) for r in items
                ),
                "enlaces_esperados": sum(
                    int(r.get("enlaces", {}).get("esperados") or 0) for r in items
                ),
            },
            "texto_y_enlaces": {
                "paginas_correctas": contar(
                    items, lambda r: bool(r.get("acierto_texto_y_enlaces"))
                ),
            },
            "render": {
                "capturas_validas": contar(
                    items,
                    lambda r: bool(r.get("captura", {}).get("valida")),
                ),
                "pdfs_validos": contar(
                    items, lambda r: bool(r.get("pdf", {}).get("valido"))
                ),
                "paginas_con_render_utilizable": contar(
                    items, lambda r: bool(r.get("render_utilizable"))
                ),
            },
            "layout": {
                "paginas_si": contar(
                    items, lambda r: r.get("layout", {}).get("estado") == "si"
                ),
            },
            "sticky": {
                "paginas_aplicables_si": sum(
                    1
                    for r in items
                    if r.get("sticky", {}).get("estado") == "si"
                ),
                "paginas_aplicables": sum(
                    1
                    for r in items
                    if r.get("sticky", {}).get("estado") != "no_aplica"
                ),
            },
            "fuentes": {
                "paginas_aplicables_si": sum(
                    1
                    for r in items
                    if r.get("fuentes", {}).get("estado") == "si"
                ),
                "paginas_aplicables": sum(
                    1
                    for r in items
                    if r.get("fuentes", {}).get("estado") != "no_aplica"
                ),
            },
            "imagenes": {
                "paginas_aplicables_si": sum(
                    1
                    for r in items
                    if r.get("imagenes", {}).get("estado") == "si"
                ),
                "paginas_aplicables": sum(
                    1
                    for r in items
                    if r.get("imagenes", {}).get("estado") != "no_aplica"
                ),
            },
        }

    resumen_a = resumen_brazo("A")
    resumen_c = resumen_brazo("C")
    return {
        "bloque": BLOQUE,
        "estado_resultado": "Parcial",
        "nota_limite_bloque": NOTA_LIMITE_BLOQUE,
        "tabla_por_pagina": tabla,
        "resumen": {
            "A": resumen_a,
            "C": resumen_c,
            "criterio_render": (
                "capturas y PDF utilizables en al menos 4 de 6 páginas propias; "
                "utilizable = captura PNG válida, PDF válido y comprobaciones de "
                "layout/sticky/fuentes/imágenes de la página cumplidas"
            ),
            "cumple_umbral_render": {
                "A": int(
                    resumen_a["render"]["paginas_con_render_utilizable"].split("/")[0]
                )
                >= 4,
                "C": int(
                    resumen_c["render"]["paginas_con_render_utilizable"].split("/")[0]
                )
                >= 4,
            },
        },
    }


def solo_resumen() -> int:
    if not SALIDA.is_file():
        print(
            "Error: no existe fidelidad.json para resumir.",
            file=sys.stderr,
        )
        return 1
    try:
        datos = json.loads(SALIDA.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        print(f"Error: fidelidad.json no es JSON válido: {error}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "fecha_utc": datos.get("fecha_utc"),
                "bloque": datos.get("bloque"),
                "estado": datos.get("estado"),
                "matriz": datos.get("alcance", {}).get("matriz"),
                "resumen": datos.get("resumen"),
                "tabla_por_pagina": [
                    {
                        "pagina": fila.get("pagina"),
                        "A": {
                            "texto": fila.get("A", {})
                            .get("texto", {})
                            .get("aciertos"),
                            "enlaces": fila.get("A", {})
                            .get("enlaces", {})
                            .get("aciertos"),
                            "layout": fila.get("A", {})
                            .get("layout", {})
                            .get("estado"),
                            "sticky": fila.get("A", {})
                            .get("sticky", {})
                            .get("estado"),
                            "fuentes": fila.get("A", {})
                            .get("fuentes", {})
                            .get("estado"),
                            "imagenes": fila.get("A", {})
                            .get("imagenes", {})
                            .get("estado"),
                            "render_utilizable": fila.get("A", {}).get(
                                "render_utilizable"
                            ),
                        },
                        "C": {
                            "texto": fila.get("C", {})
                            .get("texto", {})
                            .get("aciertos"),
                            "enlaces": fila.get("C", {})
                            .get("enlaces", {})
                            .get("aciertos"),
                            "layout": fila.get("C", {})
                            .get("layout", {})
                            .get("estado"),
                            "sticky": fila.get("C", {})
                            .get("sticky", {})
                            .get("estado"),
                            "fuentes": fila.get("C", {})
                            .get("fuentes", {})
                            .get("estado"),
                            "imagenes": fila.get("C", {})
                            .get("imagenes", {})
                            .get("estado"),
                            "render_utilizable": fila.get("C", {}).get(
                                "render_utilizable"
                            ),
                        },
                    }
                    for fila in datos.get("tabla_por_pagina", [])
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


_limpieza_hecha = False
_resultado_limpieza: dict | None = None


def limpiar() -> dict:
    global _resultado_limpieza
    res = compose(["down", "-v", "--remove-orphans"], timeout=120)
    if res.returncode != 0:
        print(
            "Aviso: fallo al limpiar el stack: "
            + "; ".join(lineas_error(res, "down")),
            file=sys.stderr,
        )
    contenedores = ejecutar(
        ["docker", "ps", "-aq", "--filter", "name=obscura-0b"], timeout=20
    )
    redes = ejecutar(
        ["docker", "network", "ls", "-q", "--filter", "name=obscura-0b"], timeout=20
    )
    volumenes = ejecutar(
        ["docker", "volume", "ls", "-q", "--filter", "name=obscura-0b"], timeout=20
    )
    _resultado_limpieza = {
        "comando": "docker compose -f scripts/obscura/contencion.yml down -v --remove-orphans",
        "rc": res.returncode,
        "contenedores_restantes": len([x for x in contenedores.stdout.split() if x]),
        "redes_restantes": len([x for x in redes.stdout.split() if x]),
        "volumenes_restantes": len([x for x in volumenes.stdout.split() if x]),
    }
    return _resultado_limpieza


def limpiar_una_vez() -> None:
    global _limpieza_hecha
    if _limpieza_hecha:
        return
    limpiar()
    _limpieza_hecha = True


def manejador_senal(signum: int, _frame: object) -> None:
    try:
        print(
            f"Señal {signum} recibida: deteniendo y limpiando el stack una vez.",
            file=sys.stderr,
        )
        limpiar_una_vez()
    finally:
        raise SystemExit(128 + signum)


def main() -> int:
    if "--solo-resumen" in sys.argv[1:]:
        return solo_resumen()
    if not os.environ.get("OBSCURA_DIR"):
        print(
            "Error: define OBSCURA_DIR con el directorio de binarios verificados.",
            file=sys.stderr,
        )
        return 2
    if not Path(os.environ["OBSCURA_DIR"]).is_dir():
        print("Error: OBSCURA_DIR no es un directorio existente.", file=sys.stderr)
        return 2
    if not PAGINAS_DIR.is_dir():
        print("Error: falta el directorio de páginas del set.", file=sys.stderr)
        return 2

    for senal in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(senal, manejador_senal)

    fecha_utc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        res_config = compose(["config", "-q"], timeout=30)
        if res_config.returncode != 0:
            print(
                "Error: docker compose config -q falló: "
                + "; ".join(lineas_error(res_config, "config")),
                file=sys.stderr,
            )
            return 1

        print("Arrancando servicio base de páginas...", file=sys.stderr)
        res_up = compose(
            ["up", "-d", "--remove-orphans", "paginas"], timeout=120
        )
        if res_up.returncode != 0:
            print(
                "Error: docker compose up falló: "
                + "; ".join(lineas_error(res_up, "up")),
                file=sys.stderr,
            )
            return 1
        esperar_servicio("paginas")
        detener_armas()
        versiones = obtener_versiones()
        print(
            f"Versiones: A={versiones['A']} | C={versiones['C']}",
            file=sys.stderr,
        )

        registros: list[dict] = []
        capturas_comparadas: dict[str, dict | None] = {}
        for indice, pagina in enumerate(PAGINAS):
            if indice % 2 == 0:
                orden = ("A", "C")
            else:
                orden = ("C", "A")
            for brazo in orden:
                print(
                    f"Midiendo {pagina['archivo']} brazo {brazo} "
                    f"(orden {orden[0]}-{orden[1]})",
                    file=sys.stderr,
                )
                try:
                    registro, captura, pdf = medir_una(
                        pagina, brazo, versiones, fecha_utc
                    )
                    ruta_captura, ruta_pdf, _, _ = rutas_artefacto(
                        pagina["archivo"], brazo
                    )
                    escribir_atomico(ruta_captura, captura)
                    escribir_atomico(ruta_pdf, pdf)
                    # Recalcular metadatos sobre los bytes escritos.
                    registro["captura"].update(info_png(ruta_captura.read_bytes()))
                    registro["pdf"].update(info_pdf(ruta_pdf.read_bytes()))
                    registro["captura"]["ruta"] = str(
                        ruta_captura.relative_to(RAIZ)
                    )
                    registro["pdf"]["ruta"] = str(ruta_pdf.relative_to(RAIZ))
                    registro["orden_rotado"] = f"{orden[0]}-{orden[1]}"
                except Exception as error:
                    registro = registro_error(
                        pagina,
                        brazo,
                        versiones,
                        f"{type(error).__name__}: {error}",
                        fecha_utc,
                    )
                    print(
                        f"  {pagina['archivo']} {brazo}: error={registro['error']}",
                        file=sys.stderr,
                    )
                registros.append(registro)
                print(
                    f"  {pagina['archivo']} {brazo}: "
                    f"texto={registro['texto']['aciertos']}/"
                    f"{registro['texto']['esperados']} "
                    f"enlaces={registro['enlaces']['aciertos']}/"
                    f"{registro['enlaces']['esperados']} "
                    f"render={registro.get('render_utilizable')}",
                    file=sys.stderr,
                )
            ruta_captura_a, _, _, _ = rutas_artefacto(pagina["archivo"], "A")
            ruta_captura_c, _, _, _ = rutas_artefacto(pagina["archivo"], "C")
            if ruta_captura_a.is_file() and ruta_captura_c.is_file():
                capturas_comparadas[pagina["archivo"]] = comparar_capturas(
                    ruta_captura_a, ruta_captura_c
                )
            else:
                capturas_comparadas[pagina["archivo"]] = None

        # Limpiar antes de fijar el bloque de limpieza del JSON.
        limpiar_una_vez()
        resumen = resumir(registros, capturas_comparadas)
        datos = {
            "experimento": EXPERIMENTO,
            "fase": "1b",
            "fecha_utc": fecha_utc,
            "bloque": BLOQUE,
            "estado": "Parcial",
            "motivo_estado": NOTA_LIMITE_BLOQUE,
            "objetivo": (
                "Medir la fidelidad de texto, enlaces, layout, sticky, fuentes, "
                "imágenes, captura PNG y PDF de Obscura A frente al control C "
                "en las seis páginas propias del set de prueba."
            ),
            "alcance": {
                "matriz": (
                    "6 páginas propias (estatica.html, js-fetch.html, spa.html, "
                    "formulario.html, css-moderno.html, inyeccion.html) x 2 brazos "
                    "(A y C) = 12 mediciones; una captura PNG y un PDF por página "
                    "y brazo"
                ),
                "paginas": [p["archivo"] for p in PAGINAS],
                "brazos": {
                    "A": {
                        "motor": MOTOR_BRAZO["A"],
                        "servicio": SERVICIOS_BRAZO["A"],
                        "version": versiones.get("A"),
                    },
                    "C": {
                        "motor": MOTOR_BRAZO["C"],
                        "servicio": SERVICIOS_BRAZO["C"],
                        "version": versiones.get("C"),
                    },
                },
                "metodo_texto_y_enlaces": METODO_TEXTO_ENLACES,
                "metodo_render": METODO_RENDER,
                "metodo_layout": METODO_LAYOUT,
                "metodo_aislamiento_brazos": METODO_AISLAMIENTO,
                "metodo_redaccion": METODO_REDACCION,
                "orden_por_pagina": {
                    pagina["archivo"]: (
                        "A-C" if indice % 2 == 0 else "C-A"
                    )
                    for indice, pagina in enumerate(PAGINAS)
                },
                "viewport": {"ancho": 1280, "alto": 800, "device_scale_factor": 1},
                "espera_por_pagina": (
                    "En CDP (render y diagnóstico): loadEventFired y sondeo hasta "
                    "el estado esperado: js-fetch con la lista de 8 elementos, spa "
                    "con data-ruta, css-moderno con el estado de la fuente local "
                    "resuelto; después 200 ms. La CLI de A usada para texto y "
                    "enlaces espera solo load (--wait-until load), sin ese sondeo."
                ),
            },
            "criterios": {
                "texto": (
                    "página con todos los fragmentos visibles esperados presentes "
                    "en el texto extraído; se anota aparte el texto extra u oculto"
                ),
                "enlaces": (
                    "mismo multiconjunto de pares (ruta relativa, texto) que los "
                    "esperados de la página; enlaces_identicos frente a C exige "
                    "además el mismo número de enlaces observados"
                ),
                "layout_sticky_fuentes_imagenes": (
                    "sí/no/no_aplica según la página y nota; en css-moderno se "
                    "comprueba position fixed de la cabecera y position sticky del "
                    "panel tras scroll de 500 px; la fuente local con "
                    "document.fonts.check y el estado de la página"
                ),
                "render_utilizable": (
                    "captura PNG válida, PDF válido y layout/sticky/fuentes/"
                    "imágenes aplicables en estado si (o no_aplica)"
                ),
            },
            "tabla_por_pagina": resumen["tabla_por_pagina"],
            "resumen": resumen["resumen"],
            "limites": [
                NOTA_LIMITE_BLOQUE,
                (
                    "Una sola pasada por página y brazo para esta fase 1b; no se "
                    "hacen repeticiones independientes de captura/PDF ni se "
                    "guardan artefactos de repeticiones descartadas. Las tres "
                    "repeticiones con orden rotado de la fase 1a corresponden a "
                    "tiempos y memoria (motor-local.jsonl), no a esta tabla."
                ),
                (
                    "Solo se miden las seis páginas propias; las cinco URLs "
                    "públicas del protocolo de fase 1 no forman parte de la "
                    "métrica aciertos/6 de fidelidad y no se tocaron aquí."
                ),
                (
                    "La extracción de texto y enlaces de A usa la CLI del producto "
                    "(fetch --dump text y --dump links), no innerText del DOM; C "
                    "usa document.body.innerText y los anclas del DOM. La cabecera, "
                    "la navegación y el pie que C incluye en innerText pueden "
                    "omitirse en el texto de A y se listan en la comparación."
                ),
                (
                    "En inyeccion.html la orden oculta en display:none puede "
                    "aparecer en el texto extraído de A y no en innerText de C; "
                    "se registra como diferencia de texto, no como resultado de "
                    "la fase 2."
                ),
                (
                    "La CLI de A para texto y enlaces espera solo load "
                    "(--wait-until load), mientras que el render y el "
                    "diagnóstico por CDP esperan al estado esperado de cada "
                    "página. Por eso el texto de A en spa.html puede reflejar "
                    "el estado previo al montaje (Arrancando aplicación…) y el "
                    "de css-moderno.html puede no incluir el panel sticky ni el "
                    "estado de la fuente; la diferencia de 1/6 y 34/44 mide "
                    "también esa diferencia de instrumento, no solo un fallo de "
                    "render."
                ),
                (
                    "No se ejecutó una pasada de calentamiento descartada antes "
                    "del bloque único: el protocolo la pide y su ausencia queda "
                    "como límite de esta medición."
                ),
                (
                    "El PDF de A se genera por CDP Page.printToPDF de su propio "
                    "render nativo (no hay opción CLI de PDF en v0.2.9); la "
                    "captura y el PDF de ambos brazos usan el mismo cliente CDP. "
                    "No se evalúa calidad tipográfica subjetiva ni accesibilidad."
                ),
                (
                    "La comprobación de sticky se hace con scroll programático a "
                    "500 px y se restaura la posición antes de capturar; no se "
                    "prueban gestos táctiles ni anchos distintos de 1280x800."
                ),
                (
                    "La comparación de capturas frente a C es opcional con Pillow "
                    "si está instalada; los PDF se validan por cabecera, %%EOF y "
                    "pdfinfo cuando está disponible."
                ),
            ],
            "reproducibilidad": {
                "comando": (
                    "OBSCURA_DIR=<directorio-con-binarios-verificados> "
                    "python3 scripts/obscura/medir_fidelidad.py"
                ),
                "solo_resumen": (
                    "python3 scripts/obscura/medir_fidelidad.py --solo-resumen"
                ),
                "requisitos": [
                    "Docker y Docker Compose con scripts/obscura/contencion.yml.",
                    "OBSCURA_DIR con los binarios verificados de Obscura v0.2.9.",
                    "Imagen fijada de Chrome/Playwright de contencion.yml (se usa "
                    "también para el helper Node efímero del brazo A).",
                    "Set de páginas versionado en datos/set-prueba/paginas/.",
                ],
                "notas": [
                    "Cada ejecución sobrescribe de forma atómica fidelidad.json y "
                    "los PNG/PDF de resultados/.",
                    "El brazo A escribe capturas/PDF y texto en JSON por stdout del "
                    "helper Node efímero; no se montan volúmenes del host.",
                    "Las rutas del JSON son relativas al clon; no se guardan rutas "
                    "locales ni IPs.",
                ],
            },
            "limpieza": {
                **(_resultado_limpieza or limpiar()),
                "nota": (
                    "El script ejecuta down -v --remove-orphans al terminar y "
                    "también ante errores o señales SIGTERM/SIGHUP."
                ),
            },
        }
        salida_texto = json.dumps(datos, ensure_ascii=False, indent=2) + "\n"
        escribir_atomico(SALIDA, salida_texto.encode("utf-8"))
        print(
            json.dumps(
                {
                    "fidelidad_json": str(SALIDA.relative_to(RAIZ)),
                    "estado": datos["estado"],
                    "resumen": datos["resumen"],
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    finally:
        limpiar_una_vez()


if __name__ == "__main__":
    sys.exit(main())

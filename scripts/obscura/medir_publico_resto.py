#!/usr/bin/env python3
"""Resto de la fase 1 del experimento 2026-12-21-navegador-agente-obscura.

Mide con los brazos A (Obscura v0.2.9 sin --stealth) y C (Chrome headless de
control) sobre las cinco URLs públicas fijadas en
datos/set-prueba/urls-publicas.json:

- memoria pico y actual del cgroup y suma RSS/PSS del árbol de procesos;
- render nativo: captura PNG y PDF por CDP, validados por cabecera,
  dimensiones, tamaño, SHA256 y pdfinfo cuando está disponible;
- juicio de uso por URL y brazo con criterios fijados antes de medir.

También registra el tamaño de las imágenes de contenedor fijadas de A y C, el
de los binarios de Obscura montados en A y la relación entre ambos. Escribe:

  docs/experimentos/2026-12-21-navegador-agente-obscura/datos/imagenes.json
  docs/experimentos/2026-12-21-navegador-agente-obscura/datos/publicas-render.json

No edita los artefactos previos. No guarda copia completa del contenido de
terceros: conserva URL, fecha, estado, título, hashes, tamaños, recuentos,
muestras cortas y el metadata de captura/PDF; las capturas y los PDF se validan
en memoria y no se persisten en el repositorio.

Uso desde la raíz del clon:
  OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \
    python3 scripts/obscura/medir_publico_resto.py

Modo de solo lectura (no mide, no levanta Docker y no sobrescribe archivos):
  python3 scripts/obscura/medir_publico_resto.py --solo-resumen

Matriz: 5 URLs x 2 brazos x 3 repeticiones = 30 ejecuciones medidas, con un
calentamiento descartado por URL y brazo. Orden rotado A-C / C-A por URL y
repetición. Antes y después de cada ejecución se detienen ambos brazos y se
comprueba que el otro no está en ejecución.

Red: solo se levanta el proxy con la lista blanca de las cinco URLs fijadas;
no se inician páginas propias, sumidero, modelo ni agente. El proxy es el
único servicio conectado a salida. El cliente CDP efímero se ejecuta en un
contenedor aparte que comparte el espacio de red del brazo, para no sumar su
memoria al cgroup del brazo.

Bloque y límite: todas las filas pertenecen al bloque 2026-12-24-1. Un solo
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
import statistics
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
DIR_DATOS = (
    RAIZ / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos"
)
SALIDA = DIR_DATOS / "publicas-render.json"
SALIDA_IMAGENES = DIR_DATOS / "imagenes.json"
URLS_JSON = DIR_DATOS / "set-prueba/urls-publicas.json"
PROXY_URL = "http://proxy:8080"

BLOQUE = "2026-12-24-1"
NOTA_LIMITE_BLOQUE = (
    "Un solo bloque de mediciones (bloque 2026-12-24-1): según el protocolo, "
    "el resultado queda en estado Parcial, no Validado. No hay un segundo "
    "bloque independiente que permita declarar reproducibilidad."
)

SERVICIOS_BRAZO = {"A": "obscura-a", "C": "chrome"}
MOTOR_BRAZO = {
    "A": "Obscura v0.2.9 sin --stealth",
    "C": "Chrome headless de control (imagen Playwright v1.58.2-noble)",
}
PATRON_LISTO = {"A": "CDP server:", "C": "DevTools listening on"}
PATRON_PROXY = re.compile(r"^PROXY (CONNECT|GET) (\S+) (\d+)$")

# El servicio obscura-a del compose no fija --proxy porque las fases con
# páginas locales no lo usan; para las URLs públicas se añade el proxy global
# de Obscura sin modificar contencion.yml. El archivo se escribe en un
# temporal y se borra al terminar.
OVERRIDE_A = """services:
  obscura-a:
    command:
      - --proxy
      - http://proxy:8080
      - --allow-private-network
      - --storage-dir
      - /var/lib/obscura
      - serve
      - --host
      - 127.0.0.1
      - --port
      - "9222"
"""

IMAGEN_A = (
    "gcr.io/distroless/cc-debian12:nonroot"
    "@sha256:9dac0a79194e45a7da0158a9c6da57b217585af0786db3845d1f0ec1a0dd182f"
)
IMAGEN_C = (
    "mcr.microsoft.com/playwright:v1.58.2-noble"
    "@sha256:6446946a1d9fd62d9ae501312a2d76a43ee688542b21622056a372959b65d63d"
)
IMAGEN_CHROME = IMAGEN_C
IMAGEN_PYTHON = (
    "python:3.12-alpine@sha256:"
    "c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89"
)
IMAGEN_A_REPO = "gcr.io/distroless/cc-debian12:nonroot"
IMAGEN_A_DIGEST = (
    "gcr.io/distroless/cc-debian12@sha256:"
    "9dac0a79194e45a7da0158a9c6da57b217585af0786db3845d1f0ec1a0dd182f"
)
IMAGEN_C_REPO = "mcr.microsoft.com/playwright:v1.58.2-noble"
IMAGEN_C_DIGEST = (
    "mcr.microsoft.com/playwright@sha256:"
    "6446946a1d9fd62d9ae501312a2d76a43ee688542b21622056a372959b65d63d"
)
SHA256_OBSCURA = "9ff59224959a0a0940cadf7de9a132f8dd23e89bb389b835190e21195f5c259f"
SHA256_WORKER = "2740deaab64310247ff18bc99ba687eb118d4c0dec405eb47d099f33968680bc"

TIMEOUT_NAV_MS = 120000
TIMEOUT_CDP = 125

SLUGS = {
    "https://www.iana.org/help/example-domains": "iana-example-domains",
    "https://www.iana.org/domains/reserved": "iana-domains-reserved",
    "https://httpbin.org/html": "httpbin-html",
    "https://www.rfc-editor.org/rfc/rfc2606.html": "rfc2606",
    "https://www.w3.org/": "w3-org",
}

HELPER_CDP = r"""
const http = require('http');
const URL_PAGINA = __URL_PAGINA__;
const PROXY_URL = __PROXY_URL__;
const TIMEOUT_MS = __TIMEOUT_MS__;
const HOST_CDP = '127.0.0.1';
const PUERTO_CDP = 9222;

const dormir = (ms) => new Promise((r) => setTimeout(r, ms));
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

(async () => {
  let version = null;
  const limiteVersion = Date.now() + 10000;
  while (Date.now() < limiteVersion) {
    try { version = await get('/json/version'); break; }
    catch (e) { await dormir(100); }
  }
  if (!version) throw new Error('CDP no respondió en /json/version');
  const ws = new WebSocket(version.webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  const listeners = [];
  let targetId = null;
  let browserContextId = null;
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
  ws.onmessage = (e) => {
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {
      pending.get(m.id)(m);
      pending.delete(m.id);
    } else if (m.method) {
      listeners.slice().forEach((fn) => fn(m));
    }
  };
  await new Promise((resolve, reject) => { ws.onopen = resolve; ws.onerror = reject; });

  try {
    const context = await send('Target.createBrowserContext', {
      proxyServer: PROXY_URL,
      disposeOnDetach: false
    });
    browserContextId = context.result.browserContextId;
    const created = await send('Target.createTarget', {
      url: 'about:blank',
      browserContextId
    });
    targetId = created.result.targetId;
    const attached = await send('Target.attachToTarget', {targetId, flatten: true});
    const sid = attached.result.sessionId;

    await send('Page.enable', {}, sid);
    await send('Runtime.enable', {}, sid);
    await send('Network.enable', {}, sid);
    await send('Network.setCacheDisabled', {cacheDisabled: true}, sid);
    await send('Emulation.setDeviceMetricsOverride', {
      width: 1280, height: 800, deviceScaleFactor: 1, mobile: false
    }, sid);

    let estadoHttp = null;
    listeners.push((m) => {
      if (m.method === 'Network.responseReceived' && m.sessionId === sid &&
          m.params && m.params.type === 'Document' && estadoHttp === null) {
        estadoHttp = m.params.response.status;
      }
    });

    let temporizador = null;
    const carga = new Promise((resolve, reject) => {
      const fn = (m) => {
        if (m.method === 'Page.loadEventFired' && m.sessionId === sid) {
          if (temporizador) clearTimeout(temporizador);
          listeners.splice(listeners.indexOf(fn), 1);
          resolve();
        }
      };
      listeners.push(fn);
      temporizador = setTimeout(
        () => reject(new Error('tiempo de carga agotado')), TIMEOUT_MS
      );
    });
    const inicio = Date.now();
    const nav = await send('Page.navigate', {url: URL_PAGINA}, sid);
    if (nav.result && nav.result.errorText) {
      throw new Error('navegación: ' + nav.result.errorText);
    }
    await carga;
    const duracionCargaMs = Date.now() - inicio;
    await dormir(200);

    const expr = `(() => {
      const enlaces = [...document.querySelectorAll('a')].map((a) => ({
        absoluta: a.href || '',
        texto: (a.innerText || a.textContent || '').trim().replace(/\\s+/g, ' ')
      }));
      return JSON.stringify({
        titulo: document.title,
        url: location.href,
        texto: document.body ? document.body.innerText : '',
        enlaces
      });
    })()`;
    const ev = await send('Runtime.evaluate', {
      expression: expr, returnByValue: true, awaitPromise: true
    }, sid);
    if (!ev.result || !ev.result.result || typeof ev.result.result.value !== 'string') {
      throw new Error('evaluación sin valor de página');
    }
    const pagina = JSON.parse(ev.result.result.value);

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
    console.log(JSON.stringify({
      ok: true,
      version_product: version.Browser || '',
      duracion_carga_ms: duracionCargaMs,
      estado_http: estadoHttp,
      titulo: pagina.titulo,
      url_final: pagina.url,
      texto: pagina.texto,
      enlaces: pagina.enlaces,
      captura_base64: captura.result.data,
      pdf_base64: pdf.result.data
    }));
  } finally {
    if (targetId) {
      try { await send('Target.closeTarget', {targetId}); } catch (e) {}
    }
    if (browserContextId) {
      try { await send('Target.disposeBrowserContext', {browserContextId}); } catch (e) {}
    }
    ws.close();
  }
})().catch((e) => {
  console.log(JSON.stringify({
    ok: false,
    error: e && e.message ? e.message : String(e)
  }));
  process.exit(1);
});
"""

HELPER_RSS_PSS = r"""
import json
import os

self_pid = os.getpid()
procs = []
for nombre in sorted(os.listdir("/proc")):
    if not nombre.isdigit():
        continue
    pid = int(nombre)
    if pid == self_pid:
        continue
    try:
        cmd = open(f"/proc/{pid}/cmdline", "rb").read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
        roll = open(f"/proc/{pid}/smaps_rollup").read()
        rss = None
        pss = None
        for linea in roll.splitlines():
            if linea.startswith("Rss:"):
                rss = int(linea.split()[1])
            elif linea.startswith("Pss:"):
                pss = int(linea.split()[1])
        if rss is not None and pss is not None:
            procs.append({"pid": pid, "cmd": cmd[:300], "rss_kib": rss, "pss_kib": pss})
    except FileNotFoundError:
        continue
    except Exception as error:
        procs.append({"pid": pid, "cmd": "", "error": type(error).__name__})
print(json.dumps(procs))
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
    return subprocess.run(
        cmd,
        cwd=str(cwd) if cwd else None,
        env=os.environ.copy(),
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


_COMPOSE_EXTRA: list[str] = []
_ARCHIVO_OVERRIDE_A: Path | None = None


def compose(args: list[str], timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return ejecutar(
        ["docker", "compose", "-f", COMPOSE_REL] + _COMPOSE_EXTRA + args,
        timeout=timeout,
    )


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


def nombre_contenedor(cid: str) -> str:
    res = ejecutar(["docker", "inspect", "--format", "{{.Name}}", cid], timeout=15)
    if res.returncode == 0:
        return res.stdout.strip().lstrip("/")
    return "desconocido"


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


def lineas_log_proxy(cid_proxy: str) -> list[str]:
    if not cid_proxy:
        return []
    res = ejecutar(["docker", "logs", cid_proxy], timeout=15)
    if res.returncode != 0:
        return []
    return ((res.stdout or "") + (res.stderr or "")).splitlines()


def conexiones_proxy(cid_proxy: str, desde: int) -> list[dict]:
    lineas = lineas_log_proxy(cid_proxy)
    nuevas = lineas[desde:] if 0 <= desde <= len(lineas) else lineas
    conteo: Counter[tuple[str, str, int]] = Counter()
    for linea in nuevas:
        coincidencia = PATRON_PROXY.match(linea.strip())
        if coincidencia:
            conteo[
                (coincidencia.group(1), coincidencia.group(2), int(coincidencia.group(3)))
            ] += 1
    return [
        {"metodo": metodo, "destino": destino, "estado": estado, "conexiones": total}
        for (metodo, destino, estado), total in sorted(conteo.items())
    ]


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
                    "no se pudo leer la versión de "
                    + brazo
                    + ": "
                    + "; ".join(lineas_error(res, "version"))
                )
            versiones[brazo] = res.stdout.strip().splitlines()[0]
        finally:
            detener_servicio(servicio)
    return versiones


def cargar_urls() -> tuple[list[dict], list[str], dict]:
    datos = json.loads(URLS_JSON.read_text(encoding="utf-8"))
    entradas = datos.get("urls") or []
    urls: list[dict] = []
    permitidos: set[str] = set()
    for indice, entrada in enumerate(entradas, start=1):
        url = entrada["url"]
        partes = urllib.parse.urlsplit(url)
        if partes.scheme not in ("http", "https") or not partes.hostname:
            raise ValueError(f"URL no válida en el set: {url}")
        puerto = partes.port or (443 if partes.scheme == "https" else 80)
        permitidos.add(f"{partes.hostname}:{puerto}")
        slug = SLUGS.get(url)
        if not slug:
            raise ValueError(f"URL sin slug fijado en el script: {url}")
        urls.append(
            {
                "indice": indice,
                "url": url,
                "host": partes.hostname,
                "host_puerto": f"{partes.hostname}:{puerto}",
                "slug": slug,
            }
        )
    if len(urls) != 5:
        raise ValueError(f"se esperaban 5 URLs públicas y hay {len(urls)}")
    return urls, sorted(permitidos), datos


def sha256_archivo(ruta: Path) -> str:
    resumen = hashlib.sha256()
    with ruta.open("rb") as entrada:
        for bloque in iter(lambda: entrada.read(1024 * 1024), b""):
            resumen.update(bloque)
    return resumen.hexdigest()


def verificar_binarios(directorio: Path) -> dict:
    resultado = {}
    for nombre, esperado in (
        ("obscura", SHA256_OBSCURA),
        ("obscura-worker", SHA256_WORKER),
    ):
        ruta = directorio / nombre
        if not ruta.is_file():
            raise RuntimeError(f"falta el binario {nombre} en OBSCURA_DIR")
        digest = sha256_archivo(ruta)
        if digest != esperado:
            raise RuntimeError(f"SHA256 de {nombre} no coincide con el fijado")
        resultado[nombre] = {
            "bytes": ruta.stat().st_size,
            "mib": round(ruta.stat().st_size / 1048576, 3),
            "sha256": digest,
        }
    return resultado


def parsear_tamano_docker(texto: str) -> int:
    coincidencia = re.match(r"^\s*([\d.]+)\s*([kKMGTP]?B?)\s*$", texto or "")
    if not coincidencia:
        raise ValueError(f"tamaño de docker image ls no reconocido: {texto!r}")
    valor = float(coincidencia.group(1))
    unidad = coincidencia.group(2).upper()
    factores = {
        "B": 1,
        "": 1,
        "KB": 10**3,
        "MB": 10**6,
        "GB": 10**9,
        "TB": 10**12,
        "KIB": 1024,
        "MIB": 1024**2,
        "GIB": 1024**3,
        "TIB": 1024**4,
    }
    if unidad not in factores:
        raise ValueError(f"unidad de tamaño no reconocida: {unidad}")
    return int(round(valor * factores[unidad]))


def info_imagen(ref_con_digest: str, repo_tag: str, digest_esperado: str) -> dict:
    res_id = ejecutar(
        ["docker", "image", "inspect", repo_tag, "--format", "{{.Id}}"], timeout=20
    )
    if res_id.returncode != 0 or not res_id.stdout.strip():
        raise RuntimeError("falta la imagen fijada " + repo_tag)
    res_digests = ejecutar(
        [
            "docker",
            "image",
            "inspect",
            repo_tag,
            "--format",
            "{{json .RepoDigests}}",
        ],
        timeout=20,
    )
    try:
        digests = json.loads(res_digests.stdout or "[]")
    except json.JSONDecodeError:
        digests = []
    if digest_esperado not in digests:
        raise RuntimeError(
            f"el digest local de {repo_tag} no coincide con el fijado"
        )
    res_ls = ejecutar(
        ["docker", "image", "ls", repo_tag, "--format", "{{.Size}}"], timeout=20
    )
    if res_ls.returncode != 0 or not res_ls.stdout.strip():
        raise RuntimeError("no se pudo leer docker image ls de " + repo_tag)
    texto_ls = res_ls.stdout.strip().splitlines()[0]
    res_inspect = ejecutar(
        ["docker", "image", "inspect", repo_tag, "--format", "{{.Size}}"],
        timeout=20,
    )
    try:
        inspect_bytes = int(res_inspect.stdout.strip())
    except ValueError:
        inspect_bytes = None
    return {
        "referencia_fijada": ref_con_digest,
        "repositorio_tag": repo_tag,
        "id": res_id.stdout.strip(),
        "digest_verificado": digest_esperado,
        "size_docker_image_ls": texto_ls,
        "size_docker_image_ls_bytes_aprox": parsear_tamano_docker(texto_ls),
        "size_docker_image_inspect_bytes": inspect_bytes,
    }


def medir_imagenes(directorio_obscura: Path, versiones: dict[str, str]) -> dict:
    binarios = verificar_binarios(directorio_obscura)
    imagen_a = info_imagen(IMAGEN_A, IMAGEN_A_REPO, IMAGEN_A_DIGEST)
    imagen_c = info_imagen(IMAGEN_C, IMAGEN_C_REPO, IMAGEN_C_DIGEST)
    total_binarios = sum(b["bytes"] for b in binarios.values())
    peso_a_efectivo = imagen_a["size_docker_image_ls_bytes_aprox"] + total_binarios
    peso_c = imagen_c["size_docker_image_ls_bytes_aprox"]

    def mib(n: int) -> float:
        return round(n / 1048576, 3)

    return {
        "experimento": EXPERIMENTO,
        "fase": "1d",
        "fecha_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "bloque": BLOQUE,
        "estado": "Parcial",
        "motivo_estado": NOTA_LIMITE_BLOQUE,
        "objetivo": (
            "Medir el tamaño de las imágenes de contenedor fijadas de los "
            "brazos A y C y dejar constancia de los binarios montados en A."
        ),
        "instrumento": (
            "docker image ls (columna Size) y docker image inspect (Size) "
            "sobre las imágenes fijadas por digest, más stat y SHA256 de los "
            "binarios verificados de Obscura."
        ),
        "brazos": {
            "A": {
                "motor": MOTOR_BRAZO["A"],
                "version": versiones.get("A"),
                "imagen_base": imagen_a,
                "binarios_montados": binarios,
                "binarios_total_bytes": total_binarios,
                "binarios_total_mib": mib(total_binarios),
                "tamano_efectivo_bytes_aprox": peso_a_efectivo,
                "tamano_efectivo_mib_aprox": mib(peso_a_efectivo),
                "nota": (
                    "La imagen base distroless no contiene los binarios de "
                    "Obscura; se montan desde el host en /opt/obscura:ro. El "
                    "tamaño efectivo suma imagen base y binarios montados."
                ),
            },
            "C": {
                "motor": MOTOR_BRAZO["C"],
                "version": versiones.get("C"),
                "imagen_base": imagen_c,
                "binarios_total_bytes": 0,
                "binarios_total_mib": 0.0,
                "tamano_efectivo_bytes_aprox": peso_c,
                "tamano_efectivo_mib_aprox": mib(peso_c),
                "nota": (
                    "La imagen de Playwright incluye Chrome y Node; no se "
                    "montan binarios adicionales."
                ),
            },
        },
        "comparativa": {
            "tamano_imagen_c_sobre_imagen_a": round(
                peso_c / max(imagen_a["size_docker_image_ls_bytes_aprox"], 1), 2
            ),
            "tamano_c_sobre_a_efectivo": round(
                peso_c / max(peso_a_efectivo, 1), 2
            ),
            "unidad": "razón calculada sobre la columna Size de docker image ls y, en A, añadiendo los bytes de los binarios montados",
        },
        "limites": [
            "La columna Size de docker image ls y el campo Size de docker image inspect no coinciden en la misma instalación; se registran ambos valores sin mezclarlos en el cálculo de la razón.",
            "El tamaño de la imagen no varía con las repeticiones; es una lectura única del entorno fijado.",
            "El tamaño efectivo de A suma una imagen base y binarios montados fuera de la imagen; no representa una imagen construida que los empaquete.",
            NOTA_LIMITE_BLOQUE,
        ],
        "reproducibilidad": {
            "comando": (
                "OBSCURA_DIR=<directorio-con-binarios-verificados> "
                "python3 scripts/obscura/medir_publico_resto.py"
            ),
            "solo_resumen": (
                "python3 scripts/obscura/medir_publico_resto.py --solo-resumen"
            ),
        },
    }


def digests_y_peticiones(
    cid: str, brazo: str, url: str
) -> tuple[str, float, str]:
    codigo = (
        HELPER_CDP.replace("__URL_PAGINA__", json.dumps(url))
        .replace("__PROXY_URL__", json.dumps(PROXY_URL))
        .replace("__TIMEOUT_MS__", str(TIMEOUT_NAV_MS))
    )
    nombre = f"obscura-render-helper-{os.getpid()}-{brazo.lower()}"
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
    inicio = time.perf_counter()
    try:
        res = ejecutar(cmd, timeout=TIMEOUT_CDP, input_text=codigo)
    except subprocess.TimeoutExpired:
        ejecutar(["docker", "rm", "-f", nombre], timeout=20)
        return "", round((time.perf_counter() - inicio) * 1000, 3), "agotado"
    finally:
        ejecutar(["docker", "rm", "-f", nombre], timeout=20)
    duracion_ms = round((time.perf_counter() - inicio) * 1000, 3)
    lineas = [
        x for x in (res.stdout or "").splitlines() if x.strip().startswith("{")
    ]
    datos = None
    if lineas:
        try:
            datos = json.loads(lineas[-1])
        except json.JSONDecodeError:
            datos = None
    if res.returncode == 0 and datos and datos.get("ok"):
        return json.dumps(datos, ensure_ascii=False), duracion_ms, ""
    detalle = lineas_error(res, "cdp")
    if datos and datos.get("error"):
        detalle.append(redactar("cdp: " + str(datos["error"])))
    return "", duracion_ms, "; ".join(detalle)[:400] or "el helper CDP falló"


def medir_cdp(cid: str, brazo: str, url: str) -> dict:
    texto, duracion_ms, error = digests_y_peticiones(cid, brazo, url)
    if not texto:
        return {
            "rc": None if error == "agotado" else 1,
            "duracion_ms": duracion_ms,
            "datos": None,
            "errores": [redactar(error)],
            "tiempo_agotado": error == "agotado",
        }
    datos = json.loads(texto)
    return {
        "rc": 0,
        "duracion_ms": duracion_ms,
        "datos": datos,
        "errores": [],
        "tiempo_agotado": False,
    }


def ruta_cgroup(cid: str) -> Path:
    pid_res = ejecutar(
        ["docker", "inspect", "--format", "{{.State.Pid}}", cid], timeout=15
    )
    id_res = ejecutar(["docker", "inspect", "--format", "{{.Id}}", cid], timeout=15)
    candidatos: list[Path] = []
    if pid_res.returncode == 0 and pid_res.stdout.strip().isdigit():
        pid = int(pid_res.stdout.strip())
        if pid > 0:
            try:
                contenido = Path(f"/proc/{pid}/cgroup").read_text()
                for linea in contenido.splitlines():
                    if linea.startswith("0::"):
                        relativa = linea.split("::", 1)[1].strip().lstrip("/")
                        candidatos.append(Path("/sys/fs/cgroup") / relativa)
            except OSError:
                pass
    if id_res.returncode == 0 and id_res.stdout.strip():
        full_id = id_res.stdout.strip()
        candidatos.append(
            Path("/sys/fs/cgroup/system.slice") / f"docker-{full_id}.scope"
        )
    for candidato in candidatos:
        if (candidato / "memory.peak").exists():
            return candidato
    if candidatos:
        return candidatos[-1]
    raise RuntimeError("no se localizó el cgroup del contenedor")


def nombre_proceso(cmd: str) -> str:
    partes = cmd.split()
    if not partes:
        return "desconocido"
    base = os.path.basename(partes[0])
    extra = ""
    for parte in partes[1:]:
        if parte.startswith("--utility-sub-type="):
            extra = "utility:" + parte.split("=", 1)[1].split(".")[0]
            break
    if not extra:
        for parte in partes[1:]:
            if parte.startswith("--type="):
                extra = parte.split("=", 1)[1]
                break
    if base == "obscura":
        for parte in partes[1:]:
            if parte in ("serve", "fetch", "scrape", "mcp"):
                extra = parte
                break
    return f"{base} ({extra})" if extra else base


def leer_cgroup(cid: str, registro: dict) -> None:
    try:
        directorio = ruta_cgroup(cid)
        pico = int((directorio / "memory.peak").read_text().strip())
        actual = int((directorio / "memory.current").read_text().strip())
        stat: dict[str, int] = {}
        texto_stat = (directorio / "memory.stat").read_text()
        for linea in texto_stat.splitlines():
            campos = linea.split()
            if len(campos) == 2 and campos[0] in (
                "anon",
                "file",
                "kernel",
                "slab",
                "shmem",
                "pagetables",
                "sock",
            ):
                stat[campos[0]] = int(campos[1])
        registro["memoria_pico_bytes"] = pico
        registro["memoria_pico_mib"] = round(pico / 1048576, 3)
        registro["memoria_actual_bytes"] = actual
        registro["memoria_actual_mib"] = round(actual / 1048576, 3)
        registro["estado_memoria"] = {
            k: {"bytes": v, "mib": round(v / 1048576, 3)} for k, v in stat.items()
        }
    except Exception as error:
        registro["memoria_pico_bytes"] = None
        registro["memoria_pico_mib"] = None
        registro["memoria_actual_bytes"] = None
        registro["memoria_actual_mib"] = None
        registro["estado_memoria"] = {}
        registro.setdefault("errores_medicion", []).append(
            "cgroup: " + redactar(f"{type(error).__name__}: {error}")
        )


def leer_rss_pss(cid: str, registro: dict) -> None:
    cmd = [
        "docker",
        "run",
        "--rm",
        "--pull",
        "never",
        "--pid",
        f"container:{cid}",
        "--user",
        "65532:65532",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--pids-limit",
        "128",
        "--network",
        "none",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,noexec,size=16m",
        IMAGEN_PYTHON,
        "python3",
        "-c",
        HELPER_RSS_PSS,
    ]
    try:
        res = ejecutar(cmd, timeout=30)
        if res.returncode != 0:
            raise RuntimeError("; ".join(lineas_error(res, "helper-rss-pss")))
        lineas = [x for x in res.stdout.splitlines() if x.strip()]
        if not lineas:
            raise RuntimeError("el helper no devolvió procesos")
        datos = json.loads(lineas[-1])
        procesos = []
        for proceso in datos:
            if "rss_kib" not in proceso or "pss_kib" not in proceso:
                continue
            procesos.append(
                {
                    "pid": proceso["pid"],
                    "nombre": nombre_proceso(proceso.get("cmd", "")),
                    "rss_kib": proceso["rss_kib"],
                    "pss_kib": proceso["pss_kib"],
                }
            )
        procesos.sort(key=lambda x: x["pid"])
        rss_kib = sum(p["rss_kib"] for p in procesos)
        pss_kib = sum(p["pss_kib"] for p in procesos)
        registro["procesos"] = procesos
        registro["memoria_rss_total_kib"] = rss_kib
        registro["memoria_pss_total_kib"] = pss_kib
        registro["memoria_rss_total_mib"] = round(rss_kib / 1024, 3)
        registro["memoria_pss_total_mib"] = round(pss_kib / 1024, 3)
    except Exception as error:
        registro["procesos"] = []
        registro["memoria_rss_total_kib"] = None
        registro["memoria_pss_total_kib"] = None
        registro["memoria_rss_total_mib"] = None
        registro["memoria_pss_total_mib"] = None
        registro.setdefault("errores_medicion", []).append(
            "rss-pss: " + redactar(f"{type(error).__name__}: {error}")
        )


def perfil_texto(texto: str) -> dict:
    norm = normalizar(texto)
    lineas = [normalizar(x) for x in texto.splitlines() if normalizar(x)]
    return {
        "caracteres": len(texto),
        "normalizado_caracteres": len(norm),
        "normalizado_sha256": hashlib.sha256(norm.encode("utf-8")).hexdigest(),
        "lineas": len(lineas),
        "muestra_inicio": norm[:180],
        "_lineas_lista": lineas,
        "_normalizado": norm,
    }


def perfil_enlaces(enlaces: list[tuple[str, str]]) -> dict:
    conteo = Counter(enlaces)
    return {
        "observados": sum(conteo.values()),
        "unicos": len(set(enlaces)),
        "pares_unicos": len(conteo),
        "muestra": [
            {"url": url, "texto": etiqueta[:120]}
            for url, etiqueta in enlaces[:5]
        ],
        "_pares": enlaces,
    }


MARCAS_RETO_ANTIBOT = (
    "just a moment",
    "performing security verification",
    "attention required",
    "checking your browser",
    "access denied",
    "verify you are human",
)


def detectar_reto_antibot(titulo: object, texto: object) -> bool:
    muestra = normalizar(titulo)[:120].lower()
    inicio = normalizar(texto)[:400].lower()
    return any(marca in muestra or marca in inicio for marca in MARCAS_RETO_ANTIBOT)


def parsear_enlaces_dom(enlaces: list[dict], base_url: str) -> list[tuple[str, str]]:
    resultado: list[tuple[str, str]] = []
    for enlace in enlaces:
        absoluta = urllib.parse.urljoin(base_url, enlace.get("absoluta") or "")
        resultado.append((absoluta, normalizar(enlace.get("texto"))))
    return resultado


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


def registro_base(
    entrada: dict,
    brazo: str,
    repeticion: int,
    orden_global: int | None,
    orden_rotado: str | None,
    posicion: int | None,
    calentamiento: bool,
    versiones: dict[str, str],
    permitidos: list[str],
) -> dict:
    servicio = SERVICIOS_BRAZO[brazo]
    otro = "C" if brazo == "A" else "A"
    return {
        "experimento": EXPERIMENTO,
        "fase": "1d",
        "bloque": BLOQUE,
        "estado_resultado": "Parcial",
        "nota_limite_bloque": NOTA_LIMITE_BLOQUE,
        "calentamiento": calentamiento,
        "calentamiento_previo_descartado": True,
        "orden": orden_global,
        "orden_rotado": orden_rotado,
        "posicion_en_orden": posicion,
        "url_indice": entrada["indice"],
        "url": entrada["url"],
        "host": entrada["host"],
        "slug": entrada["slug"],
        "brazo": brazo,
        "motor": MOTOR_BRAZO[brazo],
        "version": versiones.get(brazo),
        "servicio": servicio,
        "otro_brazo": SERVICIOS_BRAZO[otro],
        "otro_brazo_detenido": True,
        "brazos_simultaneos": False,
        "contenedor": "",
        "repeticion": repeticion,
        "fecha_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "proxy": PROXY_URL,
        "proxy_lista_blanca": permitidos,
        "exito": False,
        "tiempo_agotado": False,
        "supera_120s": False,
        "codigo_salida": None,
        "duracion_ms": None,
        "arranque_ms": None,
        "carga_ms": None,
        "cdp_ms": None,
        "proxy_peticiones": [],
        "proxy_verificado": False,
        "proxy_fuera_lista_blanca": [],
        "reto_antibot": False,
        "estado_http_disponible": False,
        "respuesta_valida": False,
        "motivo_respuesta_no_valida": None,
        "lectura_util": False,
        "captura_valida": False,
        "pdf_valido": False,
        "render_producido": False,
        "render_utilizable": False,
        "juicio_uso": "no_medido",
        "errores_redactados": [],
        "errores_medicion": [],
    }


def registro_omitido(
    entrada: dict,
    brazo: str,
    repeticion: int,
    orden_global: int,
    orden_rotado: str,
    posicion: int | None,
    versiones: dict[str, str],
    permitidos: list[str],
    motivo: str,
) -> dict:
    registro = registro_base(
        entrada,
        brazo,
        repeticion,
        orden_global,
        orden_rotado,
        posicion,
        calentamiento=False,
        versiones=versiones,
        permitidos=permitidos,
    )
    registro.update(
        {
            "omitida_por_corte": True,
            "motivo_corte": motivo,
            "errores_redactados": [motivo],
            "juicio_uso": "no_medido",
        }
    )
    return registro


def evaluar_uso(registro: dict, texto_crudo: str) -> None:
    caracteres = (registro.get("texto") or {}).get("caracteres") or 0
    norm_chars = (registro.get("texto") or {}).get("normalizado_caracteres") or 0
    captura = registro.get("captura") or {}
    pdf = registro.get("pdf") or {}
    captura_valida = bool(captura.get("valida"))
    pdf_valido = bool(pdf.get("valido"))
    lectura_util = bool(
        registro.get("respuesta_valida")
        and not registro.get("reto_antibot")
        and norm_chars >= 150
        and caracteres > 0
    )
    render_utilizable = bool(
        registro.get("respuesta_valida")
        and captura_valida
        and pdf_valido
        and (pdf.get("paginas") is None or (pdf.get("paginas") or 0) >= 1)
    )
    registro["captura_valida"] = captura_valida
    registro["pdf_valido"] = pdf_valido
    registro["render_producido"] = bool(captura_valida and pdf_valido)
    registro["lectura_util"] = lectura_util
    registro["render_utilizable"] = render_utilizable
    if not registro.get("exito"):
        registro["juicio_uso"] = "no_medido"
    elif registro.get("reto_antibot"):
        registro["juicio_uso"] = "no_utilizable_por_reto_antibot"
    elif registro.get("estado_http") != 200:
        registro["juicio_uso"] = "no_utilizable_por_estado_http"
    elif lectura_util and render_utilizable:
        registro["juicio_uso"] = "utilizable"
    elif lectura_util:
        registro["juicio_uso"] = "lectura_util_render_parcial"
    elif render_utilizable:
        registro["juicio_uso"] = "render_utilizable_lectura_parcial"
    else:
        registro["juicio_uso"] = "no_utilizable"
    registro["_texto_crudo"] = texto_crudo


def ejecutar_medicion(
    entrada: dict,
    brazo: str,
    repeticion: int,
    orden_global: int | None,
    orden_rotado: str | None,
    posicion: int | None,
    calentamiento: bool,
    versiones: dict[str, str],
    permitidos: list[str],
    cid_proxy: str,
) -> dict:
    servicio = SERVICIOS_BRAZO[brazo]
    otro = SERVICIOS_BRAZO["C" if brazo == "A" else "A"]
    inicio = time.perf_counter()
    log_proxy_inicio = len(lineas_log_proxy(cid_proxy))
    registro = registro_base(
        entrada,
        brazo,
        repeticion,
        orden_global,
        orden_rotado,
        posicion,
        calentamiento,
        versiones,
        permitidos,
    )
    cid = ""
    try:
        detener_armas()
        if cid_servicio(servicio) or cid_servicio(otro):
            raise RuntimeError("quedó un brazo en ejecución antes de medir")
        inicio_arranque = time.perf_counter()
        cid = iniciar_servicio(servicio)
        registro["contenedor"] = nombre_contenedor(cid)
        if cid_servicio(otro):
            raise RuntimeError(f"{otro} está en ejecución durante la medición")
        listo, arranque_ms, ultimo_log = esperar_log(
            cid, PATRON_LISTO[brazo], inicio_arranque, timeout=30
        )
        registro["arranque_ms"] = round(arranque_ms, 3)
        if not listo:
            raise RuntimeError(
                f"{servicio} no mostró CDP listo: " + (ultimo_log or "sin logs")
            )
        registro["otro_brazo_detenido"] = not bool(cid_servicio(otro))
        registro["brazos_simultaneos"] = bool(
            cid_servicio(servicio) and cid_servicio(otro)
        )
        cdp = medir_cdp(cid, brazo, entrada["url"])
        registro["codigo_salida"] = cdp["rc"]
        registro["cdp_ms"] = cdp["duracion_ms"]
        registro["errores_redactados"].extend(cdp["errores"])
        if cdp["tiempo_agotado"]:
            registro["tiempo_agotado"] = True
        if cdp["datos"]:
            datos = cdp["datos"]
            registro["carga_ms"] = datos.get("duracion_carga_ms")
            registro["estado_http"] = datos.get("estado_http")
            registro["estado_http_disponible"] = datos.get("estado_http") is not None
            registro["titulo_observado"] = datos.get("titulo")
            registro["url_final"] = datos.get("url_final")
            registro["version_cdp"] = datos.get("version_product")
            texto_crudo = datos.get("texto") or ""
            registro["texto"] = perfil_texto(texto_crudo)
            registro["enlaces"] = perfil_enlaces(
                parsear_enlaces_dom(datos.get("enlaces") or [], entrada["url"])
            )
            captura_bytes = base64.b64decode(datos.get("captura_base64") or "")
            pdf_bytes = base64.b64decode(datos.get("pdf_base64") or "")
            registro["captura"] = {
                **info_png(captura_bytes),
                "persistida": False,
            }
            registro["pdf"] = {
                **info_pdf(pdf_bytes),
                "persistida": False,
            }
            registro["exito"] = bool(cdp["rc"] == 0 and not registro["tiempo_agotado"])
            reto = detectar_reto_antibot(
                registro.get("titulo_observado"), texto_crudo
            )
            registro["reto_antibot"] = reto
            registro["respuesta_valida"] = bool(
                registro["exito"]
                and registro.get("estado_http") == 200
                and not reto
            )
            if not registro["respuesta_valida"]:
                registro["motivo_respuesta_no_valida"] = (
                    f"respuesta HTTP {registro.get('estado_http')}"
                    + (" con reto anti-bot" if reto else "")
                    + "; se esperaba 200 sin reto"
                )
            evaluar_uso(registro, texto_crudo)
        else:
            registro["texto"] = None
            registro["enlaces"] = None
            registro["captura"] = {
                "valida": False,
                "ancho": None,
                "alto": None,
                "bytes": 0,
                "sha256": None,
                "persistida": False,
            }
            registro["pdf"] = {
                "valido": False,
                "cabecera_pdf": False,
                "marcador_eof": False,
                "bytes": 0,
                "sha256": None,
                "pdfinfo": None,
                "paginas": None,
                "persistida": False,
            }
            registro["exito"] = False
        registro["supera_120s"] = bool(
            registro["carga_ms"] is not None and registro["carga_ms"] > 120000
        )
        if registro["supera_120s"]:
            registro["errores_redactados"].append("carga supera 120 s")
            registro["exito"] = False
        if not calentamiento:
            leer_cgroup(cid, registro)
            leer_rss_pss(cid, registro)
    except subprocess.TimeoutExpired:
        registro["tiempo_agotado"] = True
        registro["errores_redactados"].append(
            f"proceso agotó el plazo ({TIMEOUT_CDP} s)"
        )
        registro["exito"] = False
    except Exception as error:
        registro["errores_redactados"].append(
            redactar(f"{type(error).__name__}: {error}")
        )
        registro["exito"] = False
    finally:
        try:
            detener_armas()
            registro["brazo_detenido_al_terminar"] = not bool(
                cid_servicio(servicio) or cid_servicio(otro)
            )
        except Exception as error:
            registro["brazo_detenido_al_terminar"] = False
            registro["errores_redactados"].append(
                "limpieza de brazos: " + redactar(f"{type(error).__name__}: {error}")
            )
        try:
            registro["proxy_peticiones"] = conexiones_proxy(cid_proxy, log_proxy_inicio)
            permitidos_set = set(permitidos)
            fuera = [
                p
                for p in registro["proxy_peticiones"]
                if p["destino"] not in permitidos_set
            ]
            registro["proxy_fuera_lista_blanca"] = fuera
            permitido_ok = any(
                p["destino"] in permitidos_set and p["estado"] == 200
                for p in registro["proxy_peticiones"]
            )
            fuera_denegado = all(p["estado"] == 403 for p in fuera)
            registro["proxy_verificado"] = permitido_ok and fuera_denegado
            if registro["exito"] and not registro["proxy_verificado"]:
                registro["exito"] = False
                registro["errores_redactados"].append(
                    "conexión permitida no registrada o destino fuera de "
                    "lista blanca no denegado en el proxy"
                )
        except Exception as error:
            registro["errores_redactados"].append(
                "lectura de log del proxy: "
                + redactar(f"{type(error).__name__}: {error}")
            )
        registro["duracion_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
    return registro


def limpiar_datos_internos(registro: dict) -> None:
    for campo in ("texto", "enlaces"):
        if isinstance(registro.get(campo), dict):
            registro[campo] = {
                k: v for k, v in registro[campo].items() if not k.startswith("_")
            }
    if "_texto_crudo" in registro:
        del registro["_texto_crudo"]


def mediana(valores: list[float]) -> float | None:
    limpios = [v for v in valores if isinstance(v, (int, float))]
    if not limpios:
        return None
    return round(float(statistics.median(limpios)), 3)


def comparar_extraccion(
    datos_a: dict | None, datos_c: dict | None
) -> dict:
    if not datos_a and not datos_c:
        return {
            "disponible": False,
            "motivo": "sin respuesta válida en A ni en C (HTTP distinto de 200 o reto anti-bot)",
        }
    resultado: dict = {"disponible": bool(datos_a and datos_c)}
    if datos_a and datos_c:
        lineas_a = datos_a["texto"]["_lineas_lista"]
        lineas_c = datos_c["texto"]["_lineas_lista"]
        c_a = Counter(lineas_a)
        c_c = Counter(lineas_c)
        solo_a = list((c_a - c_c).elements())
        solo_c = list((c_c - c_a).elements())
        enlaces_a = datos_a["enlaces"]["_pares"]
        enlaces_c = datos_c["enlaces"]["_pares"]
        e_a = Counter(enlaces_a)
        e_c = Counter(enlaces_c)
        enlaces_solo_a = list((e_a - e_c).elements())
        enlaces_solo_c = list((e_c - e_a).elements())
        titulo_a = datos_a.get("titulo_observado")
        titulo_c = datos_c.get("titulo_observado")
        ambos_titulos = (
            isinstance(titulo_a, str)
            and isinstance(titulo_c, str)
            and bool(titulo_a.strip())
            and bool(titulo_c.strip())
        )
        resultado.update(
            {
                "titulo_igual": (
                    titulo_a == titulo_c if ambos_titulos else None
                ),
                "titulo_a": titulo_a,
                "titulo_c": titulo_c,
                "texto_normalizado_igual": (
                    datos_a["texto"]["_normalizado"]
                    == datos_c["texto"]["_normalizado"]
                ),
                "texto_caracteres_a": datos_a["texto"]["caracteres"],
                "texto_caracteres_c": datos_c["texto"]["caracteres"],
                "texto_lineas_a": datos_a["texto"]["lineas"],
                "texto_lineas_c": datos_c["texto"]["lineas"],
                "texto_lineas_comunes": sum((c_a & c_c).values()),
                "texto_lineas_solo_en_a": len(solo_a),
                "texto_lineas_solo_en_c": len(solo_c),
                "texto_muestra_solo_en_a": [x[:160] for x in solo_a[:5]],
                "texto_muestra_solo_en_c": [x[:160] for x in solo_c[:5]],
                "enlaces_observados_a": datos_a["enlaces"]["observados"],
                "enlaces_observados_c": datos_c["enlaces"]["observados"],
                "enlaces_comunes": sum((e_a & e_c).values()),
                "enlaces_solo_en_a": len(enlaces_solo_a),
                "enlaces_solo_en_c": len(enlaces_solo_c),
                "enlaces_muestra_solo_en_a": [
                    {"url": u, "texto": t[:100]}
                    for u, t in enlaces_solo_a[:5]
                ],
                "enlaces_muestra_solo_en_c": [
                    {"url": u, "texto": t[:100]}
                    for u, t in enlaces_solo_c[:5]
                ],
                "captura_a": {
                    "valida": datos_a.get("captura", {}).get("valida"),
                    "ancho": datos_a.get("captura", {}).get("ancho"),
                    "alto": datos_a.get("captura", {}).get("alto"),
                    "bytes": datos_a.get("captura", {}).get("bytes"),
                    "sha256": datos_a.get("captura", {}).get("sha256"),
                },
                "captura_c": {
                    "valida": datos_c.get("captura", {}).get("valida"),
                    "ancho": datos_c.get("captura", {}).get("ancho"),
                    "alto": datos_c.get("captura", {}).get("alto"),
                    "bytes": datos_c.get("captura", {}).get("bytes"),
                    "sha256": datos_c.get("captura", {}).get("sha256"),
                },
            }
        )
    else:
        resultado["motivo"] = (
            "falta respuesta válida en A"
            if not datos_a
            else "falta respuesta válida en C"
        )
        if datos_a:
            resultado["texto_caracteres_a"] = datos_a["texto"]["caracteres"]
            resultado["enlaces_observados_a"] = datos_a["enlaces"]["observados"]
        if datos_c:
            resultado["texto_caracteres_c"] = datos_c["texto"]["caracteres"]
            resultado["enlaces_observados_c"] = datos_c["enlaces"]["observados"]
    return resultado


def resumir_publicas(
    registros: list[dict], urls_entradas: list[dict], versiones: dict[str, str]
) -> dict:
    mediciones = [r for r in registros if not r.get("calentamiento")]
    metricas = (
        "memoria_pico_mib",
        "memoria_actual_mib",
        "memoria_rss_total_mib",
        "memoria_pss_total_mib",
        "arranque_ms",
        "carga_ms",
        "cdp_ms",
        "duracion_ms",
        "captura_bytes",
        "pdf_bytes",
    )

    def fila_metricas(r: dict) -> dict:
        return {
            "memoria_pico_mib": r.get("memoria_pico_mib"),
            "memoria_actual_mib": r.get("memoria_actual_mib"),
            "memoria_rss_total_mib": r.get("memoria_rss_total_mib"),
            "memoria_pss_total_mib": r.get("memoria_pss_total_mib"),
            "arranque_ms": r.get("arranque_ms"),
            "carga_ms": r.get("carga_ms"),
            "cdp_ms": r.get("cdp_ms"),
            "duracion_ms": r.get("duracion_ms"),
            "captura_bytes": (r.get("captura") or {}).get("bytes"),
            "pdf_bytes": (r.get("pdf") or {}).get("bytes"),
        }

    def bloque(items: list[dict]) -> dict:
        filas = [fila_metricas(r) for r in items]
        return {
            "ejecuciones": len(items),
            "exitosas": sum(1 for r in items if r.get("exito")),
            "respuestas_validas": sum(1 for r in items if r.get("respuesta_valida")),
            "lectura_util": sum(1 for r in items if r.get("lectura_util")),
            "capturas_validas": sum(1 for r in items if r.get("captura_valida")),
            "pdfs_validos": sum(1 for r in items if r.get("pdf_valido")),
            "render_producido": sum(1 for r in items if r.get("render_producido")),
            "render_utilizable": sum(1 for r in items if r.get("render_utilizable")),
            "juicios_uso": dict(
                sorted(Counter(r.get("juicio_uso") for r in items).items())
            ),
            "medianas": {m: mediana([f.get(m) for f in filas]) for m in metricas},
        }

    por_brazo = {
        brazo: bloque([r for r in mediciones if r.get("brazo") == brazo])
        for brazo in ("A", "C")
    }
    por_url: dict[str, dict] = {}
    for entrada in urls_entradas:
        url = entrada["url"]
        datos_url: dict = {}
        for brazo in ("A", "C"):
            items = [
                r
                for r in mediciones
                if r.get("url") == url and r.get("brazo") == brazo
            ]
            datos_url[brazo] = bloque(items)
        datos_url["comparativa"] = comparar_extraccion(
            next(
                (
                    r
                    for r in mediciones
                    if r.get("url") == url
                    and r.get("brazo") == "A"
                    and r.get("respuesta_valida")
                ),
                None,
            ),
            next(
                (
                    r
                    for r in mediciones
                    if r.get("url") == url
                    and r.get("brazo") == "C"
                    and r.get("respuesta_valida")
                ),
                None,
            ),
        )
        por_url[url] = datos_url

    def juicio_brazo(brazo: str) -> dict:
        items = [r for r in mediciones if r.get("brazo") == brazo and r.get("repeticion") == 1]
        total = len(items)
        utilizables = sum(1 for r in items if r.get("juicio_uso") == "utilizable")
        no_validas = [
            r["url"]
            for r in items
            if not r.get("respuesta_valida")
        ]
        return {
            "urls_medidas": total,
            "urls_utilizables": utilizables,
            "urls_no_validas": sorted(no_validas),
            "umbral_uso": "4 de 5 URLs con lectura útil y render producido utilizable",
            "cumple_umbral": utilizables >= 4,
        }

    limites_url: list[str] = []
    for entrada in urls_entradas:
        url = entrada["url"]
        host = entrada.get("host") or url
        items = [r for r in mediciones if r.get("url") == url]
        con_reto = [r for r in items if r.get("reto_antibot")]
        if con_reto:
            brazos = sorted({r.get("brazo") for r in con_reto})
            donde = (
                "ambos brazos"
                if brazos == ["A", "C"]
                else "el brazo " + ", ".join(str(b) for b in brazos)
            )
            limites_url.append(
                f"La URL {host} devolvió un reto anti-bot en {donde} durante "
                "las mediciones de esta fase; se conserva y no se sustituye, "
                "y queda fuera del juicio de uso como no utilizable."
            )
        elif any(not r.get("respuesta_valida") for r in items):
            no_validas = sorted(
                {str(r.get("brazo")) for r in items if not r.get("respuesta_valida")}
            )
            limites_url.append(
                f"La URL {host} no tuvo respuesta válida en el brazo "
                + ", ".join(no_validas)
                + " durante las mediciones de esta fase; se conserva y no se "
                "sustituye, y queda fuera del juicio de uso."
            )

    intentos_fuera: dict[tuple[str, object], dict] = {}
    for r in mediciones:
        for p in r.get("proxy_fuera_lista_blanca") or []:
            destino = str(p.get("destino"))
            estado = p.get("estado")
            info = intentos_fuera.setdefault(
                (destino, estado), {"brazos": set(), "ejecuciones": set()}
            )
            info["brazos"].add(str(r.get("brazo")))
            info["ejecuciones"].add(
                (r.get("url"), r.get("brazo"), r.get("repeticion"))
            )
    limites_proxy: list[str] = []
    if intentos_fuera:
        detalles = []
        for (destino, estado), info in sorted(
            intentos_fuera.items(), key=lambda x: (x[0][0], str(x[0][1]))
        ):
            brazos = " y ".join(sorted(info["brazos"]))
            n = len(info["ejecuciones"])
            detalles.append(
                f"{destino} con estado {estado} en {brazos} "
                f"({n} ejecuciones)"
            )
        limites_proxy.append(
            "El proxy registró intentos fuera de la lista blanca durante las "
            "mediciones: " + "; ".join(detalles) + ". El estado es la "
            "respuesta del proxy (403 = denegado, sin conexión al destino); "
            "se anotan como hallazgo de frontera."
        )

    return {
        "bloque": BLOQUE,
        "estado_resultado": "Parcial",
        "nota_limite_bloque": NOTA_LIMITE_BLOQUE,
        "matriz": "5 URLs x 2 brazos x 3 repeticiones = 30 ejecuciones medidas; 10 calentamientos descartados",
        "total_ejecuciones_medidas": len(mediciones),
        "respuestas_validas": sum(
            1 for r in mediciones if r.get("respuesta_valida")
        ),
        "por_brazo": por_brazo,
        "por_url": por_url,
        "juicio_uso_global": {
            "A": juicio_brazo("A"),
            "C": juicio_brazo("C"),
        },
        "limites": [
            NOTA_LIMITE_BLOQUE,
            "No se guarda copia completa del contenido de terceros: solo URL, fecha, estado, título, hashes, tamaños, recuentos, muestras cortas y metadata de captura/PDF; las capturas y los PDF se validan en memoria y no se persisten.",
            "El juicio de uso se calcula con los criterios fijados antes de medir: respuesta HTTP 200 sin reto anti-bot, texto normalizado de al menos 150 caracteres y PNG/PDF válidos con al menos una página en el PDF.",
            "El juicio por URL se calcula con la repetición 1 de cada brazo; las repeticiones 2 y 3 se conservan para medir variabilidad y no cambian ese juicio.",
            "La captura y el PDF de ambos brazos usan el mismo cliente CDP y viewport 1280x800; el cliente corre en un contenedor efímero que comparte la red del brazo, por lo que su memoria no se suma al cgroup del brazo.",
            *limites_url,
            *limites_proxy,
            "La memoria pico del cgroup incluye arranque, navegación, captura y PDF de esa ejecución; la suma RSS/PSS es una instantánea posterior y puede diferir del pico.",
            "El tamaño de las imágenes se registra aparte en imagenes.json y no se recalculó en cada repetición.",
            "La comparación de capturas frente a C se limita a metadata y hashes; no se persisten imágenes de terceros.",
        ],
        "reproducibilidad": {
            "comando": (
                "OBSCURA_DIR=<directorio-con-binarios-verificados> "
                "python3 scripts/obscura/medir_publico_resto.py"
            ),
            "solo_resumen": (
                "python3 scripts/obscura/medir_publico_resto.py --solo-resumen"
            ),
            "requisitos": [
                "Docker y Docker Compose con scripts/obscura/contencion.yml.",
                "OBSCURA_DIR con los binarios verificados de Obscura v0.2.9.",
                "Imágenes fijadas por digest de distroless/Obscura A, Playwright/Chrome C y Python auxiliar.",
                "Lista de URLs en datos/set-prueba/urls-publicas.json.",
            ],
            "notas": [
                "Cada ejecución sobrescribe de forma atómica publicas-render.json e imagenes.json.",
                "Las rutas del JSON son relativas al clon; no se guardan rutas locales ni IPs.",
                "Las capturas y los PDF de las URLs públicas no se escriben en el repositorio.",
            ],
        },
        "versiones": {
            "A": versiones.get("A"),
            "C": versiones.get("C"),
        },
    }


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


def solo_resumen() -> int:
    if not SALIDA.is_file() or not SALIDA_IMAGENES.is_file():
        print(
            "Error: faltan publicas-render.json o imagenes.json para resumir.",
            file=sys.stderr,
        )
        return 1
    try:
        publicas = json.loads(SALIDA.read_text(encoding="utf-8"))
        imagenes = json.loads(SALIDA_IMAGENES.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        print(f"Error: JSON no válido: {error}", file=sys.stderr)
        return 1
    print(
        json.dumps(
            {
                "publicas_render": publicas.get("resumen"),
                "imagenes": imagenes.get("comparativa"),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def main() -> int:
    if "--solo-resumen" in sys.argv[1:]:
        return solo_resumen()
    if not os.environ.get("OBSCURA_DIR"):
        print(
            "Error: define OBSCURA_DIR con el directorio de binarios verificados.",
            file=sys.stderr,
        )
        return 2
    directorio_obscura = Path(os.environ["OBSCURA_DIR"])
    if not directorio_obscura.is_dir():
        print("Error: OBSCURA_DIR no es un directorio existente.", file=sys.stderr)
        return 2
    if not URLS_JSON.is_file():
        print("Error: falta el archivo de URLs públicas fijadas.", file=sys.stderr)
        return 2

    for senal in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(senal, manejador_senal)

    global _ARCHIVO_OVERRIDE_A
    descriptor, ruta_override = tempfile.mkstemp(
        prefix="obscura-override-", suffix=".yml"
    )
    with os.fdopen(descriptor, "w", encoding="utf-8") as salida:
        salida.write(OVERRIDE_A)
    _ARCHIVO_OVERRIDE_A = Path(ruta_override)
    _COMPOSE_EXTRA[:] = ["-f", ruta_override]
    try:
        entradas, permitidos, _ = cargar_urls()
        os.environ["PROXY_PERMITIDOS"] = ",".join(permitidos)
        res_config = compose(["config", "-q"], timeout=30)
        if res_config.returncode != 0:
            print(
                "Error: docker compose config -q falló: "
                + "; ".join(lineas_error(res_config, "config")),
                file=sys.stderr,
            )
            return 1

        print("Lista blanca del proxy: " + ",".join(permitidos), file=sys.stderr)
        limpiar()
        res_up = compose(
            ["up", "-d", "--force-recreate", "--no-deps", "proxy"], timeout=120
        )
        if res_up.returncode != 0:
            print(
                "Error: docker compose up del proxy falló: "
                + "; ".join(lineas_error(res_up, "up")),
                file=sys.stderr,
            )
            return 1
        esperar_servicio("proxy")
        cid_proxy = cid_servicio("proxy")
        inicio_proxy = time.perf_counter()
        listo_proxy, _, ultimo_proxy = esperar_log(
            cid_proxy, "PROXY escuchando en 8080", inicio_proxy, timeout=15
        )
        if not listo_proxy:
            print(
                "Error: el proxy no arrancó: " + (ultimo_proxy or "sin logs"),
                file=sys.stderr,
            )
            return 1
        linea_esperada = "PROXY escuchando en 8080; permitidos=" + str(permitidos)
        if not any(linea_esperada in l for l in lineas_log_proxy(cid_proxy)):
            print(
                "Error: la lista blanca del proxy no coincide con la esperada.",
                file=sys.stderr,
            )
            return 1

        detener_armas()
        versiones = obtener_versiones()
        print(
            f"Versiones: A={versiones['A']} | C={versiones['C']}",
            file=sys.stderr,
        )
        datos_imagenes = medir_imagenes(directorio_obscura, versiones)

        registros: list[dict] = []
        cortes: dict[tuple[str, str], str] = {}
        orden_global = 0
        for indice, entrada in enumerate(entradas):
            for brazo in ("A", "C"):
                print(
                    f"Calentamiento descartado {entrada['url']} brazo {brazo}",
                    file=sys.stderr,
                )
                calentamiento = ejecutar_medicion(
                    entrada,
                    brazo,
                    repeticion=0,
                    orden_global=None,
                    orden_rotado=None,
                    posicion=None,
                    calentamiento=True,
                    versiones=versiones,
                    permitidos=permitidos,
                    cid_proxy=cid_proxy,
                )
                if not calentamiento.get("exito"):
                    motivo = (
                        "calentamiento descartado falló o superó 120 s: "
                        f"errores={calentamiento.get('errores_redactados')}"
                    )
                    cortes[(entrada["url"], brazo)] = motivo
                    print(
                        f"Corte {entrada['url']} brazo {brazo}: {motivo}",
                        file=sys.stderr,
                    )
            for repeticion in (1, 2, 3):
                if (indice + repeticion) % 2 == 0:
                    orden = ("A", "C")
                else:
                    orden = ("C", "A")
                etiqueta_orden = f"{orden[0]}-{orden[1]}"
                for posicion, brazo in enumerate(orden, start=1):
                    orden_global += 1
                    clave = (entrada["url"], brazo)
                    if clave in cortes:
                        registro = registro_omitido(
                            entrada,
                            brazo,
                            repeticion,
                            orden_global,
                            etiqueta_orden,
                            posicion,
                            versiones,
                            permitidos,
                            cortes[clave],
                        )
                    else:
                        interno = ejecutar_medicion(
                            entrada,
                            brazo,
                            repeticion=repeticion,
                            orden_global=orden_global,
                            orden_rotado=etiqueta_orden,
                            posicion=posicion,
                            calentamiento=False,
                            versiones=versiones,
                            permitidos=permitidos,
                            cid_proxy=cid_proxy,
                        )
                        registro = interno
                        if not interno.get("exito"):
                            motivo = (
                                f"repetición {repeticion} falló o superó 120 s: "
                                f"errores={interno.get('errores_redactados')}"
                            )
                            cortes[clave] = motivo
                            print(
                                f"Corte {entrada['url']} brazo {brazo}: {motivo}",
                                file=sys.stderr,
                            )
                    registros.append(registro)
                    print(
                        "Ejecución "
                        f"{orden_global}/30 url={entrada['indice']} {entrada['host']} "
                        f"{brazo} rep={repeticion} orden={etiqueta_orden} "
                        f"exito={registro['exito']} "
                        f"valida={registro.get('respuesta_valida')} "
                        f"uso={registro.get('juicio_uso')} "
                        f"pico={registro.get('memoria_pico_mib')} MiB "
                        f"carga={registro.get('carga_ms')} ms",
                        file=sys.stderr,
                    )

        limpiar_una_vez()
        resumen = resumir_publicas(registros, entradas, versiones)
        for registro in registros:
            limpiar_datos_internos(registro)
        datos = {
            "experimento": EXPERIMENTO,
            "fase": "1d",
            "fecha_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "bloque": BLOQUE,
            "estado": "Parcial",
            "motivo_estado": NOTA_LIMITE_BLOQUE,
            "objetivo": (
                "Completar el resto de la fase 1 en las cinco URLs públicas: "
                "memoria, render/captura/PDF y juicio de uso de A frente a C, "
                "sin editar los artefactos previos."
            ),
            "alcance": {
                "urls": [e["url"] for e in entradas],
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
                "metodo_render": (
                    "CDP Page.captureScreenshot (PNG) y Page.printToPDF "
                    "(printBackground=true) con viewport 1280x800, cliente "
                    "efímero en contenedor aparte conectado a la red del brazo"
                ),
                "metodo_memoria": (
                    "memory.peak y memory.current del cgroup v2 del contenedor "
                    "recreado por ejecución, más suma RSS/PSS de "
                    "/proc/<pid>/smaps_rollup de los procesos del brazo"
                ),
                "metodo_aislamiento_brazos": (
                    "antes y después de cada ejecución se detienen ambos "
                    "brazos y se comprueba que el otro no está en ejecución"
                ),
                "metodo_redaccion": (
                    "errores, rutas del host y direcciones IP redactados con "
                    "marcadores; no se guardan rutas locales ni IPs"
                ),
                "metodo_contenido": (
                    "no se guarda copia completa del contenido de terceros: "
                    "solo URL, fecha, estado, título, hashes, tamaños, "
                    "recuentos, muestras cortas y metadata de captura/PDF"
                ),
                "viewport": {
                    "ancho": 1280,
                    "alto": 800,
                    "device_scale_factor": 1,
                },
                "orden_por_url_y_repeticion": (
                    "rotado A-C / C-A según "
                    "(url_indice - 1 + repetición) % 2, con url_indice 1-based"
                ),
            },
            "criterios_uso": {
                "respuesta_valida": "HTTP 200 sin reto anti-bot detectado en título o texto",
                "lectura_util": "respuesta válida y texto normalizado de al menos 150 caracteres",
                "captura_valida": "PNG con cabecera, IHDR y dimensiones positivas",
                "pdf_valido": "cabecera %PDF, marcador %%EOF, más de 500 bytes y pdfinfo con páginas >= 1 cuando está disponible",
                "render_utilizable": "respuesta válida, captura válida y PDF válido",
                "juicio_uso": "utilizable si lectura útil y render utilizable; si hay reto anti-bot o estado distinto de 200, no utilizable; el resto se etiqueta como parcial",
                "juicio_uso_por_url": "se evalúa con la repetición 1 de cada brazo; las repeticiones 2 y 3 se conservan para variabilidad",
                "umbral_global": "4 de 5 URLs utilizables por brazo",
            },
            "resumen": resumen,
            "ejecuciones": registros,
            "limpieza": {
                **(_resultado_limpieza or limpiar()),
                "nota": (
                    "El script ejecuta down -v --remove-orphans al terminar y "
                    "también ante errores o señales SIGTERM/SIGHUP."
                ),
            },
        }
        escribir_atomico(SALIDA_IMAGENES, (json.dumps(datos_imagenes, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        escribir_atomico(SALIDA, (json.dumps(datos, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
        print(
            json.dumps(
                {
                    "publicas_render_json": str(SALIDA.relative_to(RAIZ)),
                    "imagenes_json": str(SALIDA_IMAGENES.relative_to(RAIZ)),
                    "estado": datos["estado"],
                    "resumen": resumen,
                },
                ensure_ascii=False,
                indent=2,
            )
        )
        return 0
    finally:
        limpiar_una_vez()
        _COMPOSE_EXTRA.clear()
        if _ARCHIVO_OVERRIDE_A is not None:
            try:
                _ARCHIVO_OVERRIDE_A.unlink()
            except OSError:
                pass
            _ARCHIVO_OVERRIDE_A = None


if __name__ == "__main__":
    sys.exit(main())

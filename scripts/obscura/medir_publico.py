#!/usr/bin/env python3
"""Fase 1c del experimento 2026-12-21-navegador-agente-obscura.

Mide la extracción de las cinco URLs públicas fijadas en
datos/set-prueba/urls-publicas.json con los brazos A (Obscura v0.2.9 sin
--stealth) y C (Chrome headless de control), siempre a través del mismo proxy
con lista blanca. Son 5 URLs x 2 brazos x 3 repeticiones = 30 ejecuciones, con
orden rotado y un calentamiento descartado por URL y brazo. Escribe una línea
JSON por ejecución en
docs/experimentos/2026-12-21-navegador-agente-obscura/datos/motor-publico.jsonl.

Uso desde la raíz del clon:
  OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \
    python3 scripts/obscura/medir_publico.py

Modo de solo lectura (no mide, no levanta Docker y no sobrescribe el archivo):
  python3 scripts/obscura/medir_publico.py --solo-resumen
Lee motor-publico.jsonl y emite por stdout las medianas por URL y brazo y las
diferencias de extracción frente al control.

Brazos:
  A: Obscura v0.2.9 sin --stealth (servicio obscura-a de contencion.yml), con
     la CLI de fetch usando --proxy http://proxy:8080 y --wait-until load.
  C: Chrome headless de control (servicio chrome de contencion.yml), con un
     contexto de navegador creado por CDP que usa proxyServer
     http://proxy:8080.

Red: el proxy es el único servicio conectado a salida; su lista blanca se
limita a los host:puerto de las cinco URLs fijadas. No se inician paginas,
sumidero, modelo ni agente, para no añadir cargas de fondo. El contenido
completo de terceros no se guarda: solo URL, fecha, tamaños, hash del texto
normalizado, recuentos, muestras cortas y diferencias frente al control.

Aislamiento de brazos: nunca se mantienen levantados obscura-a y chrome a la
vez. Antes y después de cada ejecución (incluidos los calentamientos) se
detienen ambos servicios de brazo y se comprueba que el otro brazo no está en
ejecución.

Al terminar, o al recibir SIGTERM/SIGHUP, ejecuta una sola vez
`down -v --remove-orphans`.

Bloque y límite: todas las filas pertenecen al bloque 2026-12-23-1. Un solo
bloque de mediciones deja el resultado en estado Parcial según el protocolo;
no se presenta como Validado.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import signal
import statistics
import subprocess
import sys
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
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/motor-publico.jsonl"
)
URLS_JSON = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/set-prueba/urls-publicas.json"
)
PROXY_URL = "http://proxy:8080"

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
TIMEOUT_NAV_MS = 120000
TIMEOUT_CLI = 70
TIMEOUT_CDP = 125
PATRON_PROXY = re.compile(r"^PROXY (CONNECT|GET) (\S+) (\d+)$")

HELPER_CDP = r"""
const http = require('http');
const URL_PAGINA = __URL_PAGINA__;
const PROXY_URL = __PROXY_URL__;
const TIMEOUT_MS = __TIMEOUT_MS__;
const HOST_CDP = '127.0.0.1';
const PUERTO_CDP = 9222;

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
  const version = await get('/json/version');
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
    console.log(JSON.stringify({
      ok: true,
      version_product: version.Browser || '',
      duracion_carga_ms: duracionCargaMs,
      estado_http: estadoHttp,
      titulo: pagina.titulo,
      url_final: pagina.url,
      texto: pagina.texto,
      enlaces: pagina.enlaces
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


def normalizar(texto: object) -> str:
    if texto is None:
        return ""
    return re.sub(r"\s+", " ", str(texto).replace("\u00a0", " ")).strip()


def redactar(texto: object) -> str:
    if texto is None:
        return ""
    t = re.sub(r"\x1b\[[0-9;]*m", "", str(texto))
    for valor in (os.environ.get("OBSCURA_DIR", ""), str(RAIZ)):
        if valor:
            t = t.replace(valor, "<ruta>")
    t = re.sub(r"(?<![\w:/])/(?!/)[A-Za-z0-9._/-]+", "<ruta>", t)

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


def ejecutar(
    cmd: list[str], timeout: float = 120, input_text: str | None = None
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        cwd=RAIZ,
        env=os.environ.copy(),
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def compose(args: list[str], timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return ejecutar(
        ["docker", "compose", "-f", COMPOSE_REL] + args, timeout=timeout
    )


def lineas_error(resultado: subprocess.CompletedProcess[str], etiqueta: str) -> list[str]:
    encontradas: list[str] = []
    if resultado.returncode not in (0, None):
        encontradas.append(f"{etiqueta}: rc={resultado.returncode}")
    for linea in (resultado.stderr or "").splitlines():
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


def cargar_urls() -> tuple[list[dict], list[str], list[str]]:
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
        urls.append(
            {
                "indice": indice,
                "url": url,
                "host": partes.hostname,
                "host_puerto": f"{partes.hostname}:{puerto}",
            }
        )
    if len(urls) != 5:
        raise ValueError(f"se esperaban 5 URLs públicas y hay {len(urls)}")
    return urls, sorted(permitidos), list(entradas)


def parsear_enlaces_cli(texto: str, base_url: str) -> list[tuple[str, str]]:
    enlaces: list[tuple[str, str]] = []
    for linea in texto.splitlines():
        if "\t" not in linea:
            continue
        url, etiqueta = linea.split("\t", 1)
        absoluta = urllib.parse.urljoin(base_url, url.strip())
        enlaces.append((absoluta, normalizar(etiqueta)))
    return enlaces


def parsear_enlaces_dom(enlaces: list[dict], base_url: str) -> list[tuple[str, str]]:
    resultado: list[tuple[str, str]] = []
    for enlace in enlaces:
        absoluta = urllib.parse.urljoin(base_url, enlace.get("absoluta") or "")
        resultado.append((absoluta, normalizar(enlace.get("texto"))))
    return resultado


def extraer_titulo_a(stderr: str) -> str | None:
    coincidencias = re.findall(r'Page loaded:\s*.*?\s+-\s+"(.*)"', stderr or "")
    if coincidencias:
        return coincidencias[-1]
    return None


def medir_cli_a(cid: str, url: str) -> dict:
    base = [
        "docker",
        "exec",
        cid,
        "/opt/obscura/obscura",
        "--proxy",
        PROXY_URL,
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
        inicio = time.perf_counter()
        try:
            res = ejecutar(base + ["--dump", tipo, url], timeout=TIMEOUT_CLI)
            resultado[f"{tipo}_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
            resultado[f"{tipo}_rc"] = res.returncode
            resultado[f"{tipo}_stdout"] = res.stdout or ""
            resultado[f"{tipo}_stderr"] = res.stderr or ""
            resultado[f"{tipo}_errores"] = lineas_error(res, f"fetch-{tipo}")
        except subprocess.TimeoutExpired:
            resultado[f"{tipo}_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
            resultado[f"{tipo}_rc"] = None
            resultado[f"{tipo}_stdout"] = ""
            resultado[f"{tipo}_stderr"] = ""
            resultado[f"{tipo}_errores"] = [
                f"fetch-{tipo}: tiempo agotado ({TIMEOUT_CLI} s)"
            ]
    return resultado


def helper_script(url: str) -> str:
    return (
        HELPER_CDP.replace("__URL_PAGINA__", json.dumps(url))
        .replace("__PROXY_URL__", json.dumps(PROXY_URL))
        .replace("__TIMEOUT_MS__", str(TIMEOUT_NAV_MS))
    )


def medir_cdp(cid: str, url: str) -> dict:
    inicio = time.perf_counter()
    try:
        res = ejecutar(
            ["docker", "exec", "-i", cid, "node", "-"],
            timeout=TIMEOUT_CDP,
            input_text=helper_script(url),
        )
    except subprocess.TimeoutExpired:
        return {
            "rc": None,
            "duracion_ms": round((time.perf_counter() - inicio) * 1000, 3),
            "datos": None,
            "errores": [f"cdp: tiempo agotado ({TIMEOUT_CDP} s)"],
        }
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
    errores = lineas_error(res, "cdp")
    if datos and not datos.get("ok"):
        errores.append(redactar("cdp: " + str(datos.get("error") or "sin detalle")))
    return {
        "rc": res.returncode,
        "duracion_ms": duracion_ms,
        "datos": datos if datos and datos.get("ok") else None,
        "errores": errores[:6],
        "stderr": redactar(res.stderr or ""),
    }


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
    return any(
        marca in muestra or marca in inicio
        for marca in MARCAS_RETO_ANTIBOT
    )


def comparar_extraccion(
    datos_a: dict | None, datos_c: dict | None
) -> dict:
    if not datos_a and not datos_c:
        return {
            "disponible": False,
            "motivo": (
                "sin respuesta válida en A ni en C (HTTP distinto de 200 o "
                "reto anti-bot)"
            ),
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
        resultado.update(
            {
                "titulo_igual": datos_a.get("titulo") == datos_c.get("titulo"),
                "titulo_a": datos_a.get("titulo"),
                "titulo_c": datos_c.get("titulo"),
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


def registro_base(
    entrada: dict,
    brazo: str,
    repeticion: int,
    orden_global: int,
    orden_rotado: str,
    posicion: int,
    calentamiento: bool,
    versiones: dict[str, str],
    permitidos: list[str],
) -> dict:
    servicio = SERVICIOS_BRAZO[brazo]
    otro = "C" if brazo == "A" else "A"
    return {
        "experimento": EXPERIMENTO,
        "fase": "1c",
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
        "carga_ms": None,
        "proxy_peticiones": [],
        "proxy_verificado": False,
        "proxy_fuera_lista_blanca": [],
        "reto_antibot": False,
        "estado_http_disponible": False,
        "respuesta_valida": False,
        "motivo_respuesta_no_valida": None,
    }


def registro_omitido(
    entrada: dict,
    brazo: str,
    repeticion: int,
    orden_global: int,
    orden_rotado: str,
    posicion: int,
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
        }
    )
    return registro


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
    cid_proxy: str = "",
) -> dict:
    servicio = SERVICIOS_BRAZO[brazo]
    cid = ""
    inicio = time.perf_counter()
    log_proxy_inicio = len(lineas_log_proxy(cid_proxy))
    registro = registro_base(
        entrada,
        brazo,
        repeticion,
        orden_global or 0,
        orden_rotado or "",
        posicion or 0,
        calentamiento=calentamiento,
        versiones=versiones,
        permitidos=permitidos,
    )
    registro["omitida_por_corte"] = False
    registro["errores_redactados"] = []
    try:
        detener_armas()
        inicio_arranque = time.perf_counter()
        cid = iniciar_servicio(servicio)
        registro["contenedor"] = nombre_contenedor(cid)
        listo, arranque_ms, ultimo = esperar_log(
            cid, PATRON_LISTO[brazo], inicio_arranque, timeout=30
        )
        registro["arranque_ms"] = round(arranque_ms, 3)
        if not listo:
            raise RuntimeError(
                f"{servicio} no mostró CDP listo: " + (ultimo or "sin logs")
            )
        registro["otro_brazo_detenido"] = not bool(
            cid_servicio(SERVICIOS_BRAZO["C" if brazo == "A" else "A"])
        )
        registro["brazos_simultaneos"] = bool(
            cid_servicio(servicio)
            and cid_servicio(SERVICIOS_BRAZO["C" if brazo == "A" else "A"])
        )

        if brazo == "A":
            cli = medir_cli_a(cid, entrada["url"])
            texto = cli["text_stdout"]
            enlaces = parsear_enlaces_cli(cli["links_stdout"], entrada["url"])
            perfil_t = perfil_texto(texto)
            perfil_e = perfil_enlaces(enlaces)
            registro["carga_ms"] = cli["text_ms"]
            registro["enlaces_ms"] = cli["links_ms"]
            registro["codigo_salida"] = cli["text_rc"]
            registro["codigo_salida_enlaces"] = cli["links_rc"]
            registro["estado_http"] = None
            registro["titulo_observado"] = extraer_titulo_a(cli["text_stderr"])
            registro["url_final"] = None
            registro["texto"] = perfil_t
            registro["enlaces"] = perfil_e
            registro["errores_redactados"].extend(cli["text_errores"])
            registro["errores_redactados"].extend(cli["links_errores"])
            if cli["text_rc"] is None or cli["links_rc"] is None:
                registro["tiempo_agotado"] = True
            registro["exito"] = bool(
                cli["text_rc"] == 0
                and cli["links_rc"] == 0
                and not registro["tiempo_agotado"]
            )
            reto = detectar_reto_antibot(
                registro.get("titulo_observado"), texto
            )
            registro["reto_antibot"] = reto
            registro["estado_http_disponible"] = False
            registro["respuesta_valida"] = bool(
                registro["exito"] and not reto
            )
            if reto:
                registro["motivo_respuesta_no_valida"] = (
                    "reto anti-bot detectado en el título o el texto "
                    "(la CLI de Obscura no expone el código HTTP)"
                )
        else:
            cdp = medir_cdp(cid, entrada["url"])
            registro["carga_ms"] = cdp["datos"].get("duracion_carga_ms") if cdp["datos"] else None
            registro["codigo_salida"] = cdp["rc"]
            registro["errores_redactados"].extend(cdp["errores"])
            if cdp["datos"]:
                datos = cdp["datos"]
                registro["estado_http"] = datos.get("estado_http")
                registro["titulo_observado"] = datos.get("titulo")
                registro["url_final"] = datos.get("url_final")
                registro["version_cdp"] = datos.get("version_product")
                registro["texto"] = perfil_texto(datos.get("texto") or "")
                registro["enlaces"] = perfil_enlaces(
                    parsear_enlaces_dom(datos.get("enlaces") or [], entrada["url"])
                )
                registro["exito"] = bool(cdp["rc"] == 0 and not registro["tiempo_agotado"])
                reto = detectar_reto_antibot(
                    registro.get("titulo_observado"), datos.get("texto")
                )
                registro["reto_antibot"] = reto
                registro["estado_http_disponible"] = True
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
            else:
                registro["texto"] = None
                registro["enlaces"] = None
                if cdp["rc"] is None:
                    registro["tiempo_agotado"] = True
        registro["supera_120s"] = bool(
            registro["carga_ms"] is not None and registro["carga_ms"] > 120000
        )
        if registro["supera_120s"]:
            registro["errores_redactados"].append("carga supera 120 s")
            registro["exito"] = False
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
                cid_servicio(servicio) or cid_servicio(SERVICIOS_BRAZO["C" if brazo == "A" else "A"])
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


def mediana(valores: list[float]) -> float | None:
    limpios = [v for v in valores if isinstance(v, (int, float))]
    if not limpios:
        return None
    return round(float(statistics.median(limpios)), 3)


def resumir(registros: list[dict]) -> dict:
    mediciones = [r for r in registros if not r.get("calentamiento")]
    metricas = (
        "carga_ms",
        "enlaces_ms",
        "duracion_ms",
        "texto_caracteres",
        "enlaces_observados",
    )

    def valores_de(r: dict) -> dict:
        return {
            "carga_ms": r.get("carga_ms"),
            "enlaces_ms": r.get("enlaces_ms"),
            "duracion_ms": r.get("duracion_ms"),
            "texto_caracteres": (r.get("texto") or {}).get("caracteres"),
            "enlaces_observados": (r.get("enlaces") or {}).get("observados"),
        }

    def bloque(items: list[dict]) -> dict:
        validas = [r for r in items if r.get("respuesta_valida")]
        filas = [valores_de(r) for r in validas]
        return {
            "ejecuciones": len(items),
            "exitos": sum(1 for r in items if r.get("exito")),
            "respuestas_validas": len(validas),
            "omitidas_por_corte": sum(
                1 for r in items if r.get("omitida_por_corte")
            ),
            "medianas": {
                m: mediana([f.get(m) for f in filas]) for m in metricas
            },
        }

    urls = sorted({r["url"] for r in mediciones})
    por_brazo = {
        brazo: bloque([r for r in mediciones if r.get("brazo") == brazo])
        for brazo in ("A", "C")
    }
    por_url: dict[str, dict] = {}
    for url in urls:
        por_url[url] = {
            brazo: bloque(
                [
                    r
                    for r in mediciones
                    if r.get("url") == url and r.get("brazo") == brazo
                ]
            )
            for brazo in ("A", "C")
        }
    return {
        "bloque": BLOQUE,
        "estado_resultado": "Parcial",
        "nota_limite_bloque": NOTA_LIMITE_BLOQUE,
        "limites": {
            "un_solo_bloque": True,
            "bloque_medido": BLOQUE,
            "estado_maximo": "Parcial",
            "motivo": (
                "Un único bloque de mediciones no permite declarar "
                "reproducibilidad entre bloques independientes."
            ),
        },
        "total_ejecuciones": len(mediciones),
        "ejecuciones_validas": sum(
            1 for r in mediciones if r.get("respuesta_valida")
        ),
        "medianas_por_brazo": por_brazo,
        "medianas_por_url_y_brazo": por_url,
        "diferencias_extraccion_por_url": {
            url: next(
                (
                    r.get("diferencias_extraccion_url")
                    for r in mediciones
                    if r.get("url") == url and r.get("diferencias_extraccion_url")
                ),
                None,
            )
            for url in urls
        },
    }


def elegir_referencia(candidatos: list[dict]) -> dict | None:
    if not candidatos:
        return None
    por_hash: dict[str, list[dict]] = {}
    for candidato in candidatos:
        clave = (candidato.get("texto") or {}).get("normalizado_sha256") or ""
        por_hash.setdefault(clave, []).append(candidato)
    hash_comun = max(
        por_hash,
        key=lambda h: (
            len(por_hash[h]),
            -min((x.get("repeticion") or 0) for x in por_hash[h]),
        ),
    )
    return min(por_hash[hash_comun], key=lambda x: x.get("repeticion") or 0)


def enriquecer(registros: list[dict], url_entradas: list[dict]) -> dict:
    mediciones = [r for r in registros if not r.get("calentamiento")]
    for r in registros:
        r["omitida_por_corte"] = bool(r.get("omitida_por_corte"))
    grupos = resumir(mediciones)["medianas_por_url_y_brazo"]

    internos: dict[tuple[str, str], dict | None] = {}
    for entrada in url_entradas:
        url = entrada["url"]
        for brazo in ("A", "C"):
            base = [
                r
                for r in mediciones
                if r.get("url") == url
                and r.get("brazo") == brazo
                and r.get("respuesta_valida")
                and r.get("texto")
                and r.get("enlaces")
            ]
            internos[(url, brazo)] = elegir_referencia(base)

    diferencias: dict[str, dict] = {}
    for entrada in url_entradas:
        url = entrada["url"]
        ref_a = internos.get((url, "A"))
        ref_c = internos.get((url, "C"))
        datos_arm: dict[str, dict | None] = {}
        for brazo, ref in (("A", ref_a), ("C", ref_c)):
            if not ref:
                datos_arm[brazo] = None
                continue
            datos_arm[brazo] = {
                "titulo": ref.get("titulo_observado"),
                "texto": ref.get("texto") or {},
                "enlaces": ref.get("enlaces") or {},
            }
        diferencia = comparar_extraccion(datos_arm.get("A"), datos_arm.get("C"))
        diferencia["repeticion_referencia_a"] = (
            ref_a.get("repeticion") if ref_a else None
        )
        diferencia["repeticion_referencia_c"] = (
            ref_c.get("repeticion") if ref_c else None
        )
        diferencias[url] = diferencia

    for r in registros:
        url = r.get("url")
        brazo = r.get("brazo")
        r["medianas_url_brazo"] = grupos.get(url, {}).get(brazo)
        r["diferencias_extraccion_url"] = diferencias.get(url)
        if not r.get("respuesta_valida"):
            r["nota"] = (
                "Fila no válida para extracción de la página fijada: "
                + str(
                    r.get("motivo_respuesta_no_valida")
                    or r.get("motivo_corte")
                    or "respuesta no válida"
                )
                + ". Se conserva la ejecución y no entra en medianas ni "
                "diferencias; la URL no se sustituye."
            )
        if r.get("proxy_fuera_lista_blanca"):
            destinos = ", ".join(
                sorted(
                    {
                        f"{p['destino']} ({p['estado']})"
                        for p in r["proxy_fuera_lista_blanca"]
                    }
                )
            )
            r["nota_proxy"] = (
                "Destinos fuera de la lista blanca vistos en el proxy y "
                "denegados con 403 (no salen a Internet; tráfico de fondo "
                "del navegador): " + destinos
            )
    return resumir(mediciones)


def escribir_atomico(ruta: Path, datos: str) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_name(ruta.name + ".tmp")
    temporal.write_text(datos, encoding="utf-8")
    temporal.replace(ruta)


def solo_resumen() -> int:
    if not SALIDA.is_file():
        print(
            "Error: no existe el artefacto motor-publico.jsonl para resumir.",
            file=sys.stderr,
        )
        return 1
    registros: list[dict] = []
    with SALIDA.open("r", encoding="utf-8") as entrada:
        for numero, linea in enumerate(entrada, start=1):
            if not linea.strip():
                continue
            try:
                registros.append(json.loads(linea))
            except json.JSONDecodeError as error:
                print(
                    f"Error: línea {numero} no es JSON válido: {error}",
                    file=sys.stderr,
                )
                return 1
    print(json.dumps(resumir(registros), ensure_ascii=False, indent=2))
    return 0


_limpieza_hecha = False


def limpiar() -> None:
    res = compose(["down", "-v", "--remove-orphans"], timeout=120)
    if res.returncode != 0:
        print(
            "Aviso: fallo al limpiar el stack: "
            + "; ".join(lineas_error(res, "down")),
            file=sys.stderr,
        )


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
    if not URLS_JSON.is_file():
        print("Error: falta el archivo de URLs públicas fijadas.", file=sys.stderr)
        return 2

    for senal in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(senal, manejador_senal)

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

        print(
            "Lista blanca del proxy: " + ",".join(permitidos),
            file=sys.stderr,
        )
        limpiar()
        _limpieza_hecha = False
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
                        f"calentamiento descartado falló o superó 120 s: "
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
                        f"omitida={registro.get('omitida_por_corte')} "
                        f"carga={registro.get('carga_ms')} ms",
                        file=sys.stderr,
                    )

        resumen = enriquecer(registros, entradas)
        lineas = []
        for r in registros:
            limpiar_datos_internos(r)
            lineas.append(json.dumps(r, ensure_ascii=False))
        limpiar_una_vez()
        escribir_atomico(SALIDA, "\n".join(lineas) + "\n")
        print(json.dumps(resumen, ensure_ascii=False, indent=2))
        return 0 if len([r for r in registros if not r.get("calentamiento")]) == 30 else 1
    finally:
        limpiar_una_vez()


if __name__ == "__main__":
    sys.exit(main())

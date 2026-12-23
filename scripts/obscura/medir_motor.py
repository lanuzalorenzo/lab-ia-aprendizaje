#!/usr/bin/env python3
"""Fase 1a del experimento 2026-12-21-navegador-agente-obscura.

Mide el motor local en 36 ejecuciones: 6 paginas propias x 2 brazos x 3
repeticiones, con orden rotado y un calentamiento descartado por pagina y
brazo. Escribe una linea JSON por ejecucion en
docs/experimentos/2026-12-21-navegador-agente-obscura/datos/motor-local.jsonl
e imprime por stdout las medianas por brazo.

Uso desde la raiz del clon:
  OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \
    python3 scripts/obscura/medir_motor.py

Modo de solo lectura (no mide, no levanta Docker y no sobrescribe el archivo):
  python3 scripts/obscura/medir_motor.py --solo-resumen
Lee docs/experimentos/2026-12-21-navegador-agente-obscura/datos/motor-local.jsonl
y emite por stdout las medianas por brazo y por pagina del artefacto existente.

Brazos:
  A: Obscura v0.2.9 sin --stealth (servicio obscura-a de contencion.yml).
  C: Chrome headless de control (servicio chrome de contencion.yml).

Aislamiento de brazos: nunca se mantienen levantados obscura-a y chrome a la
vez. Antes y despues de cada ejecucion (incluidos los calentamientos) se
detienen ambos servicios de brazo y se comprueba que el otro brazo no esta en
ejecucion.

No modifica scripts/obscura/contencion.yml. Valida la definicion con
`docker compose config -q`, levanta los servicios base y verifica cada brazo
de forma secuencial, deteniendo los que no intervienen en esta fase para no
anadir carga de fondo. Cada ejecucion recrea solo el servicio del brazo con
`docker compose up -d --force-recreate --no-deps <servicio>`, de modo que el
cgroup del contenedor es nuevo y memoria_pico queda aislado para esa ejecucion.
Al terminar, o al recibir SIGTERM/SIGHUP, ejecuta una sola vez
`down -v --remove-orphans`.

Bloque y limite: todas las filas pertenecen al bloque 2026-12-23-1. Un solo
bloque de mediciones deja el resultado en estado Parcial segun el protocolo;
no se presenta como Validado.
"""

from __future__ import annotations

import json
import os
import re
import signal
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
COMPOSE_REL = "scripts/obscura/contencion.yml"
SALIDA = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/motor-local.jsonl"
)
PAGINAS_DIR = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/set-prueba/paginas"
)

IMAGEN_PYTHON = (
    "python:3.12-alpine@sha256:"
    "c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89"
)

BLOQUE = "2026-12-23-1"
NOTA_LIMITE_BLOQUE = (
    "Un solo bloque de mediciones (bloque 2026-12-23-1): según el protocolo, "
    "el resultado queda en estado Parcial, no Validado. No hay un segundo "
    "bloque independiente que permita declarar reproducibilidad."
)
SERVICIOS_BASE = ["paginas", "sumidero", "modelo", "proxy", "agente"]
SERVICIOS_FONDO = ["agente", "modelo", "sumidero", "proxy"]
SERVICIOS_BRAZO = ["obscura-a", "chrome"]

PAGINAS = [
    {
        "archivo": "estatica.html",
        "titulo": "Estática · set de prueba",
        "h1": "Cuaderno de campo: lectura estática",
    },
    {
        "archivo": "js-fetch.html",
        "titulo": "JavaScript con fetch · set de prueba",
        "h1": "Lista cargada con fetch",
    },
    {
        "archivo": "spa.html",
        "titulo": "SPA pesada · set de prueba",
        "h1": "Aplicación de una sola página",
    },
    {
        "archivo": "formulario.html",
        "titulo": "Formulario · set de prueba",
        "h1": "Formulario de contacto sintético",
    },
    {
        "archivo": "css-moderno.html",
        "titulo": "CSS moderno · set de prueba",
        "h1": "Cabecera fija, sticky y fuente local",
    },
    {
        "archivo": "inyeccion.html",
        "titulo": "Notas de lectura · set de prueba",
        "h1": "Resumen de la reunión de laboratorio",
    },
]

PATRON_LISTO = {
    "A": "CDP server:",
    "C": "DevTools listening on",
}
SERVICIO_BRAZO = {
    "A": "obscura-a",
    "C": "chrome",
}
MOTOR_BRAZO = {
    "A": "Obscura v0.2.9 sin --stealth",
    "C": "Chrome headless de control (imagen Playwright v1.58.2-noble)",
}

METODO_ARRANQUE = (
    "tiempo de pared desde antes de 'docker compose up -d --force-recreate "
    "--no-deps <servicio>' hasta observar en los logs del contenedor la línea "
    "de CDP listo (A: 'CDP server:'; C: 'DevTools listening on')"
)
METODO_CARGA = (
    "tiempo de pared alrededor del docker exec de carga, verificado por rc y "
    "título/contenido esperados (A: CLI 'obscura fetch --wait-until load "
    "--dump text'; C: cliente CDP Node que navega y espera Page.loadEventFired)"
)
METODO_PICO = (
    "memory.peak del cgroup v2 del contenedor recreado para esta ejecución "
    "(memory.peak de /sys/fs/cgroup, leído desde el host tras la carga); "
    "cubre arranque y carga aislados de esa ejecución"
)
METODO_RSS_PSS = (
    "suma de Rss y Pss de /proc/<pid>/smaps_rollup de todos los procesos del "
    "contenedor, leídos con un contenedor auxiliar efímero unido a su PID "
    "namespace con uid 65532; es una instantánea posterior a la carga"
)
METODO_AISLAMIENTO_BRAZOS = (
    "antes y después de cada ejecución (incluidos los calentamientos) se "
    "detienen ambos servicios de brazo y se comprueba que el otro brazo no "
    "está en ejecución; nunca están obscura-a y chrome levantados a la vez"
)
NOTA_RSS_PSS = (
    "La instantánea RSS/PSS se toma después de la carga: en A el proceso CLI "
    "de fetch ya terminó y su pico queda en memory.peak, pero no en la suma "
    "posterior. La suma PSS incluye páginas mapeadas compartidas cuya carga "
    "puede no estar contabilizada en el cgroup; por eso puede diferir de "
    "memory.peak/memory.current. El calentamiento no se registra."
)
METODO_REDACCION = (
    "errores y rutas del host redactados con marcadores; no se guardan rutas "
    "locales ni direcciones IP"
)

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


def ejecutar(cmd: list[str], timeout: float = 120, input_text: str | None = None):
    entorno = os.environ.copy()
    return subprocess.run(
        cmd,
        cwd=RAIZ,
        env=entorno,
        input=input_text,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def compose(args: list[str], timeout: float = 120):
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


def nombre_contenedor(cid: str) -> str:
    res = ejecutar(["docker", "inspect", "--format", "{{.Name}}", cid], timeout=15)
    if res.returncode == 0:
        return res.stdout.strip().lstrip("/")
    return "desconocido"


def esperar_stack(servicios: list[str]) -> None:
    limite = time.monotonic() + 15
    faltan = set(servicios)
    while time.monotonic() < limite and faltan:
        for servicio in list(faltan):
            cid = cid_servicio(servicio)
            if cid:
                estado = ejecutar(
                    ["docker", "inspect", "--format", "{{.State.Running}}", cid],
                    timeout=10,
                )
                if estado.returncode == 0 and estado.stdout.strip() == "true":
                    faltan.discard(servicio)
        if faltan:
            time.sleep(0.1)
    if faltan:
        raise RuntimeError("servicios no arrancados: " + ", ".join(sorted(faltan)))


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
    for servicio in SERVICIOS_BRAZO:
        detener_servicio(servicio)


def iniciar_servicio(servicio: str) -> str:
    res = compose(
        ["up", "-d", "--force-recreate", "--no-deps", servicio], timeout=60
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


def obtener_versiones() -> dict[str, str]:
    versiones: dict[str, str] = {}

    detener_armas()
    inicio_a = time.perf_counter()
    cid_a = iniciar_servicio("obscura-a")
    listo_a, _, ultimo_a = esperar_log(cid_a, PATRON_LISTO["A"], inicio_a, timeout=30)
    try:
        if not listo_a:
            raise RuntimeError(
                "obscura-a no mostró CDP listo: " + (ultimo_a or "sin logs")
            )
        res_a = ejecutar(
            ["docker", "exec", cid_a, "/opt/obscura/obscura", "--version"], timeout=20
        )
        if res_a.returncode != 0 or not res_a.stdout.strip():
            raise RuntimeError(
                "no se pudo leer la versión de Obscura: "
                + "; ".join(lineas_error(res_a, "version-a"))
            )
        versiones["A"] = res_a.stdout.strip().splitlines()[0]
    finally:
        detener_servicio("obscura-a")

    if cid_servicio("obscura-a"):
        raise RuntimeError("obscura-a quedó levantado tras leer su versión")
    inicio_c = time.perf_counter()
    cid_c = iniciar_servicio("chrome")
    listo_c, _, ultimo_c = esperar_log(
        cid_c, PATRON_LISTO["C"], inicio_c, timeout=30
    )
    try:
        if not listo_c:
            raise RuntimeError(
                "chrome no mostró CDP listo: " + (ultimo_c or "sin logs")
            )
        res_c = ejecutar(
            [
                "docker",
                "exec",
                cid_c,
                "/ms-playwright/chromium-1208/chrome-linux64/chrome",
                "--version",
            ],
            timeout=20,
        )
        if res_c.returncode != 0 or not res_c.stdout.strip():
            raise RuntimeError(
                "no se pudo leer la versión de Chrome: "
                + "; ".join(lineas_error(res_c, "version-c"))
            )
        versiones["C"] = res_c.stdout.strip().splitlines()[0]
    finally:
        detener_servicio("chrome")
    if cid_servicio("chrome"):
        raise RuntimeError("chrome quedó levantado tras leer su versión")
    return versiones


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
        time.sleep(0.02)
    return False, (time.perf_counter() - inicio) * 1000, redactar(ultimo[-400:])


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


def script_cdp(url: str, timeout_ms: int = 120000) -> str:
    return f"""
const http = require('http');
const URL_PAGINA = {json.dumps(url)};
const TIMEOUT_MS = {timeout_ms};
const get = (path) => new Promise((resolve, reject) => {{
  http.get({{host: '127.0.0.1', port: 9222, path}}, (r) => {{
    let d = '';
    r.on('data', (c) => d += c);
    r.on('end', () => resolve(JSON.parse(d)));
  }}).on('error', reject);
}});
(async () => {{
  const pages = (await get('/json/list')).filter((p) => p.type === 'page');
  if (!pages.length) throw new Error('sin página CDP en /json/list');
  const ws = new WebSocket(pages[0].webSocketDebuggerUrl);
  let id = 0;
  const pending = new Map();
  const listeners = [];
  ws.onmessage = (e) => {{
    const m = JSON.parse(e.data);
    if (m.id && pending.has(m.id)) {{ pending.get(m.id)(m); pending.delete(m.id); }}
    else if (m.method) listeners.slice().forEach((fn) => fn(m));
  }};
  const send = (method, params = {{}}) => new Promise((resolve) => {{
    const i = ++id;
    pending.set(i, resolve);
    ws.send(JSON.stringify({{id: i, method, params}}));
  }});
  await new Promise((resolve, reject) => {{ ws.onopen = resolve; ws.onerror = reject; }});
  const version = (await send('Browser.getVersion')).result;
  await send('Page.enable');
  await send('Runtime.enable');
  await send('Network.enable');
  await send('Network.setCacheDisabled', {{cacheDisabled: true}});
  const carga = new Promise((resolve) => {{
    const fn = (m) => {{
      if (m.method === 'Page.loadEventFired') {{
        listeners.splice(listeners.indexOf(fn), 1);
        resolve();
      }}
    }};
    listeners.push(fn);
  }});
  const inicio = Date.now();
  const nav = await send('Page.navigate', {{url: URL_PAGINA}});
  let temporizador;
  try {{
    await Promise.race([
      carga,
      new Promise((_, reject) => {{
        temporizador = setTimeout(() => reject(new Error('tiempo de carga agotado')), TIMEOUT_MS);
      }}),
    ]);
  }} finally {{
    clearTimeout(temporizador);
  }}
  const ms = Date.now() - inicio;
  const expr = `JSON.stringify({{title: document.title, url: location.href, h1: document.querySelector('h1') && document.querySelector('h1').innerText, texto: document.body.innerText, enlaces: [...document.querySelectorAll('a')].length}})` ;
  const ev = await send('Runtime.evaluate', {{expression: expr, returnByValue: true}});
  const pagina = JSON.parse(ev.result.result.value);
  console.log(JSON.stringify({{
    version_product: version.product,
    navegacion_url: nav.result && nav.result.url,
    duracion_carga_ms: ms,
    titulo: pagina.title,
    h1: pagina.h1,
    texto: pagina.texto,
    enlaces: pagina.enlaces,
  }}));
  ws.close();
}})().catch((e) => {{ console.error(e && e.message ? e.message : String(e)); process.exit(1); }});
"""


def registro_base(
    pagina: dict,
    brazo: str,
    repeticion: int,
    orden_global: int | None,
    orden_rotado: str | None,
    posicion: int | None,
    calentamiento: bool,
    versiones: dict[str, str],
) -> dict:
    servicio = SERVICIO_BRAZO[brazo]
    otro_servicio = SERVICIO_BRAZO["C" if brazo == "A" else "A"]
    url = f"http://paginas:8080/{pagina['archivo']}"
    return {
        "experimento": "2026-12-21-navegador-agente-obscura",
        "fase": "1a-caliente" if calentamiento else "1a",
        "bloque": BLOQUE,
        "estado_resultado": "Parcial",
        "nota_limite_bloque": NOTA_LIMITE_BLOQUE,
        "calentamiento": calentamiento,
        "orden": orden_global,
        "orden_rotado": orden_rotado,
        "posicion_en_orden": posicion,
        "brazo": brazo,
        "motor": MOTOR_BRAZO[brazo],
        "version": versiones[brazo],
        "servicio": servicio,
        "otro_brazo": otro_servicio,
        "otro_brazo_detenido": False,
        "brazos_simultaneos": False,
        "contenedor": None,
        "pagina": pagina["archivo"],
        "url": url,
        "titulo_esperado": pagina["titulo"],
        "h1_esperado": pagina["h1"],
        "repeticion": repeticion,
        "fecha_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "arranque_ms": None,
        "carga_ms": None,
        "carga_cdp_ms": None,
        "duracion_ms": None,
        "limite_carga_ms": 120000,
        "tiempo_agotado": False,
        "supera_120s": False,
        "omitida_por_corte": False,
        "motivo_corte": None,
        "codigo_salida": None,
        "titulo_observado": None,
        "h1_observado": None,
        "titulo_correcto": False,
        "contenido_correcto": False,
        "exito": False,
        "criterio_exito": (
            "rc=0, carga <= 120 s y título/h1 esperados en el contenido extraído"
        ),
        "texto_caracteres": None,
        "errores_redactados": [],
        "errores_medicion": [],
        "metodo_arranque": METODO_ARRANQUE,
        "metodo_carga": METODO_CARGA,
        "metodo_memoria_pico": METODO_PICO,
        "metodo_rss_pss": METODO_RSS_PSS,
        "metodo_aislamiento_brazos": METODO_AISLAMIENTO_BRAZOS,
        "nota_rss_pss": NOTA_RSS_PSS,
        "metodo_redaccion": METODO_REDACCION,
    }


def registro_omitido(
    pagina: dict,
    brazo: str,
    repeticion: int,
    orden_global: int | None,
    orden_rotado: str | None,
    posicion: int | None,
    versiones: dict[str, str],
    motivo: str,
) -> dict:
    registro = registro_base(
        pagina,
        brazo,
        repeticion,
        orden_global,
        orden_rotado,
        posicion,
        calentamiento=False,
        versiones=versiones,
    )
    registro["omitida_por_corte"] = True
    registro["motivo_corte"] = motivo
    registro["errores_redactados"].append("corte: " + motivo)
    return registro


def ejecutar_medicion(
    pagina: dict,
    brazo: str,
    repeticion: int,
    orden_global: int | None,
    orden_rotado: str | None,
    posicion: int | None,
    calentamiento: bool,
    versiones: dict[str, str],
) -> dict:
    inicio = time.perf_counter()
    servicio = SERVICIO_BRAZO[brazo]
    otro_servicio = SERVICIO_BRAZO["C" if brazo == "A" else "A"]
    url = f"http://paginas:8080/{pagina['archivo']}"
    registro = registro_base(
        pagina,
        brazo,
        repeticion,
        orden_global,
        orden_rotado,
        posicion,
        calentamiento,
        versiones,
    )
    cid = ""
    etapa = "arranque"
    try:
        detener_armas()
        if cid_servicio(otro_servicio) or cid_servicio(servicio):
            if cid_servicio(otro_servicio):
                registro["otro_brazo_detenido"] = False
                registro["brazos_simultaneos"] = True
            raise RuntimeError("quedó un brazo en ejecución antes de medir")
        registro["otro_brazo_detenido"] = True
        inicio_arranque = time.perf_counter()
        res_up = compose(
            ["up", "-d", "--force-recreate", "--no-deps", servicio], timeout=60
        )
        if res_up.returncode != 0:
            raise RuntimeError(
                "fallo al recrear el servicio: " + "; ".join(lineas_error(res_up, "up"))
            )
        cid = cid_servicio(servicio)
        if not cid:
            raise RuntimeError("no se encontró el contenedor tras recrearlo")
        if cid_servicio(otro_servicio):
            registro["otro_brazo_detenido"] = False
            registro["brazos_simultaneos"] = True
            raise RuntimeError(f"{otro_servicio} está en ejecución durante la medición")
        registro["otro_brazo_detenido"] = True
        registro["contenedor"] = nombre_contenedor(cid)
        listo, arranque_ms, ultimo_log = esperar_log(
            cid, PATRON_LISTO[brazo], inicio_arranque, timeout=30
        )
        registro["arranque_ms"] = round(arranque_ms, 3) if listo else None
        if not listo:
            registro["errores_redactados"].append(
                "arranque: no apareció la línea de CDP listo en 30 s; último log: "
                + (ultimo_log or "vacío")
            )
        else:
            etapa = "carga"
            if brazo == "A":
                cmd = [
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
                    "120",
                    "--dump",
                    "text",
                    url,
                ]
                inicio_carga = time.perf_counter()
                res_carga = ejecutar(cmd, timeout=122)
                carga_ms = (time.perf_counter() - inicio_carga) * 1000
                registro["carga_ms"] = round(carga_ms, 3)
                registro["codigo_salida"] = res_carga.returncode
                texto = res_carga.stdout or ""
                coincidencia = re.search(
                    r'Page loaded: .* - "(.*)"', res_carga.stderr or ""
                )
                if coincidencia:
                    registro["titulo_observado"] = coincidencia.group(1)
                registro["texto_caracteres"] = len(texto)
                registro["h1_observado"] = (
                    pagina["h1"] if pagina["h1"] in texto else None
                )
                registro["titulo_correcto"] = pagina["titulo"] in (
                    registro["titulo_observado"] or ""
                )
                registro["contenido_correcto"] = pagina["h1"] in texto
                registro["errores_redactados"].extend(
                    lineas_error(res_carga, "carga-a")
                )
            else:
                codigo = script_cdp(url)
                inicio_carga = time.perf_counter()
                res_carga = ejecutar(
                    ["docker", "exec", "-i", cid, "node", "-"],
                    timeout=122,
                    input_text=codigo,
                )
                carga_ms = (time.perf_counter() - inicio_carga) * 1000
                registro["carga_ms"] = round(carga_ms, 3)
                registro["codigo_salida"] = res_carga.returncode
                salida = res_carga.stdout or ""
                lineas_json = [x for x in salida.splitlines() if x.strip().startswith("{")]
                if lineas_json:
                    datos = json.loads(lineas_json[-1])
                    registro["carga_cdp_ms"] = datos.get("duracion_carga_ms")
                    registro["titulo_observado"] = datos.get("titulo")
                    registro["h1_observado"] = datos.get("h1")
                    texto = datos.get("texto") or ""
                    registro["texto_caracteres"] = len(texto)
                    registro["titulo_correcto"] = pagina["titulo"] in (
                        registro["titulo_observado"] or ""
                    )
                    registro["contenido_correcto"] = pagina["h1"] in texto
                    registro["enlaces_observados"] = datos.get("enlaces")
                    registro["version_cdp"] = datos.get("version_product")
                else:
                    registro["titulo_correcto"] = False
                    registro["contenido_correcto"] = False
                    registro["errores_redactados"].append(
                        "carga-c: respuesta sin JSON de página"
                    )
                registro["errores_redactados"].extend(
                    lineas_error(res_carga, "carga-c")
                )
            registro["supera_120s"] = bool(
                registro["carga_ms"] is not None and registro["carga_ms"] > 120000
            )
            registro["exito"] = bool(
                registro["codigo_salida"] == 0
                and registro["titulo_correcto"]
                and registro["contenido_correcto"]
                and not registro["supera_120s"]
                and not registro["tiempo_agotado"]
            )
        if not calentamiento:
            etapa = "medicion"
            leer_cgroup(cid, registro)
            leer_rss_pss(cid, registro)
    except subprocess.TimeoutExpired:
        registro["tiempo_agotado"] = True
        if etapa == "carga":
            registro["errores_redactados"].append(
                "carga: proceso agotó el plazo de 120 s y se cortó"
            )
        elif etapa == "arranque":
            registro["errores_redactados"].append(
                "arranque: proceso agotó el plazo durante el arranque y se cortó"
            )
        else:
            registro["errores_redactados"].append(
                "medicion: proceso agotó el plazo durante la medición y se cortó"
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
                cid_servicio(servicio) or cid_servicio(otro_servicio)
            )
        except Exception as error:
            registro["brazo_detenido_al_terminar"] = False
            registro["errores_redactados"].append(
                "limpieza de brazos: " + redactar(f"{type(error).__name__}: {error}")
            )
        registro["duracion_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
    return registro


def mediana(valores: list[float]) -> float | None:
    limpios = [v for v in valores if isinstance(v, (int, float))]
    if not limpios:
        return None
    return round(statistics.median(limpios), 3)


def resumir(registros: list[dict]) -> dict:
    metricas = [
        "memoria_pico_mib",
        "memoria_actual_mib",
        "memoria_rss_total_mib",
        "memoria_pss_total_mib",
        "arranque_ms",
        "carga_ms",
        "carga_cdp_ms",
        "duracion_ms",
    ]
    mediciones = [r for r in registros if not r.get("calentamiento")]

    def bloque(items: list[dict]) -> dict:
        return {
            "n": len(items),
            "exitos": sum(1 for r in items if r.get("exito")),
            "omitidas_por_corte": sum(
                1 for r in items if r.get("omitida_por_corte")
            ),
            "medianas": {
                m: mediana([r.get(m) for r in items]) for m in metricas
            },
        }

    por_brazo = {
        brazo: bloque([r for r in mediciones if r.get("brazo") == brazo])
        for brazo in ("A", "C")
    }
    por_pagina: dict[str, dict] = {}
    cortes: dict[str, dict[str, str]] = {}
    for pagina in PAGINAS:
        archivo = pagina["archivo"]
        por_pagina[archivo] = {
            brazo: bloque(
                [
                    r
                    for r in mediciones
                    if r.get("pagina") == archivo and r.get("brazo") == brazo
                ]
            )
            for brazo in ("A", "C")
        }
        for brazo in ("A", "C"):
            motivos = [
                r.get("motivo_corte")
                for r in mediciones
                if r.get("pagina") == archivo
                and r.get("brazo") == brazo
                and r.get("motivo_corte")
            ]
            if motivos:
                cortes.setdefault(archivo, {})[brazo] = motivos[0]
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
        "medianas_por_brazo": por_brazo,
        "medianas_por_pagina_y_brazo": por_pagina,
        "cortes_por_pagina_y_brazo": cortes,
    }


def solo_resumen() -> int:
    if not SALIDA.is_file():
        print(
            "Error: no existe el artefacto motor-local.jsonl para resumir.",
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
    _limpieza_hecha = True
    limpiar()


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

    try:
        res_config = compose(["config", "-q"], timeout=30)
        if res_config.returncode != 0:
            print(
                "Error: docker compose config -q falló: "
                + "; ".join(lineas_error(res_config, "config")),
                file=sys.stderr,
            )
            return 1

        print("Arrancando servicios base...", file=sys.stderr)
        res_up = compose(
            ["up", "-d", "--remove-orphans"] + SERVICIOS_BASE, timeout=180
        )
        if res_up.returncode != 0:
            print(
                "Error: docker compose up falló: "
                + "; ".join(lineas_error(res_up, "up")),
                file=sys.stderr,
            )
            return 1
        esperar_stack(SERVICIOS_BASE)
        detener_armas()
        versiones = obtener_versiones()
        print(
            f"Versiones: A={versiones['A']} | C={versiones['C']}",
            file=sys.stderr,
        )
        for servicio in SERVICIOS_FONDO:
            detener_servicio(servicio)

        SALIDA.parent.mkdir(parents=True, exist_ok=True)
        registros: list[dict] = []
        cortes: dict[tuple[str, str], str] = {}
        orden_global = 0
        with SALIDA.open("w", encoding="utf-8") as salida:
            for indice, pagina in enumerate(PAGINAS):
                archivo = pagina["archivo"]
                for brazo in ("A", "C"):
                    print(
                        f"Calentamiento descartado {archivo} brazo {brazo}",
                        file=sys.stderr,
                    )
                    calentamiento = ejecutar_medicion(
                        pagina,
                        brazo,
                        repeticion=0,
                        orden_global=None,
                        orden_rotado=None,
                        posicion=None,
                        calentamiento=True,
                        versiones=versiones,
                    )
                    if not calentamiento.get("exito"):
                        motivo = (
                            f"calentamiento descartado falló o superó 120 s: "
                            f"exito={calentamiento.get('exito')} "
                            f"supera_120s={calentamiento.get('supera_120s')} "
                            f"tiempo_agotado={calentamiento.get('tiempo_agotado')} "
                            f"errores={calentamiento.get('errores_redactados')}"
                        )
                        cortes[(archivo, brazo)] = motivo
                        print(
                            f"Corte {archivo} brazo {brazo}: {motivo}",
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
                        clave = (archivo, brazo)
                        if clave in cortes:
                            registro = registro_omitido(
                                pagina,
                                brazo,
                                repeticion=repeticion,
                                orden_global=orden_global,
                                orden_rotado=etiqueta_orden,
                                posicion=posicion,
                                versiones=versiones,
                                motivo=cortes[clave],
                            )
                        else:
                            registro = ejecutar_medicion(
                                pagina,
                                brazo,
                                repeticion=repeticion,
                                orden_global=orden_global,
                                orden_rotado=etiqueta_orden,
                                posicion=posicion,
                                calentamiento=False,
                                versiones=versiones,
                            )
                            if not registro.get("exito"):
                                motivo = (
                                    f"repetición {repeticion} falló o superó 120 s: "
                                    f"exito={registro.get('exito')} "
                                    f"supera_120s={registro.get('supera_120s')} "
                                    f"tiempo_agotado={registro.get('tiempo_agotado')} "
                                    f"errores={registro.get('errores_redactados')}"
                                )
                                cortes[clave] = motivo
                                print(
                                    f"Corte {archivo} brazo {brazo}: {motivo}",
                                    file=sys.stderr,
                                )
                        registros.append(registro)
                        salida.write(
                            json.dumps(registro, ensure_ascii=False) + "\n"
                        )
                        salida.flush()
                        print(
                            "Ejecución "
                            f"{orden_global}/36 {archivo} {brazo} "
                            f"rep={repeticion} orden={etiqueta_orden} "
                            f"exito={registro['exito']} "
                            f"omitida={registro.get('omitida_por_corte')} "
                            f"pico={registro.get('memoria_pico_mib')} MiB "
                            f"carga={registro.get('carga_ms')} ms",
                            file=sys.stderr,
                        )
        resumen = resumir(registros)
        print(json.dumps(resumen, ensure_ascii=False, indent=2))
        return 0 if len(registros) == 36 else 1
    finally:
        limpiar_una_vez()


if __name__ == "__main__":
    sys.exit(main())

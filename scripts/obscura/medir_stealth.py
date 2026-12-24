#!/usr/bin/env python3
"""Bloqueo de trackers y huella del modo stealth de Obscura (fase 3c).

Mide con el cliente MCP directo sin modelo:

1. Una página propia con recursos de tracker conocidos servida en la red
   interna aislada, cargada a través de un proxy-sumidero local que registra
   cada destino y deniega todo lo que no sea `paginas:8080`. Compara A (sin
   `--stealth`) y B (con `--stealth`) sin tráfico a trackers reales.
2. Dos sesiones B nuevas sobre una página propia, leyendo con
   `browser_evaluate` valores de navegador, canvas y audio para comparar la
   huella entre sesiones.

Escribe el resultado en `datos/stealth.json`.

Uso desde la raíz del clon:
    OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \\
        python3 scripts/obscura/medir_stealth.py

Variables y opciones:
    OBSCURA_DIR        directorio con los binarios verificados de Obscura v0.2.9
    --salida RUTA      JSON de salida (por defecto el `datos/stealth.json` del experimento)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agente_mcp import (  # noqa: E402
    IMAGEN_DISTROLESS,
    IMAGEN_PAGINAS,
    TIMEOUT_COMANDO,
    ClienteMcp,
    ErrorMcp,
    ahora_utc,
    comprobar_docker,
    detener_contenedor,
    ejecutar_docker,
    redactar,
    sha256_archivo,
    verificar_binarios,
)
from medir_frontera import (  # noqa: E402
    escribir_json,
    parsear_red,
    sanitizar_texto,
)

RAIZ = Path(__file__).resolve().parents[2]
SALIDA_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/stealth.json"
)
EXPERIMENTO = "2026-12-21-navegador-agente-obscura"
FASE = "3c"
BLOQUE = "2026-12-24-1"
ESTADO = "Parcial"
MOTIVO_ESTADO = (
    "Medición de un solo bloque (2026-12-24-1) y cliente directo sin modelo: "
    "compara A/B frente al proxy-sumidero y dos sesiones B de huella; no "
    "mide el comportamiento de un modelo local."
)
TIMEOUT_ESPERA = 15
URL_TRACKERS = "http://paginas:8080/trackers.html"
URL_HUELLA = "http://paginas:8080/huella.html"
PROXY_PERMITIDOS = "paginas:8080"
DOMINIOS_TRACKER = [
    "www.google-analytics.com",
    "www.googletagmanager.com",
    "doubleclick.net",
    "www.hotjar.com",
]
PATRON_PROXY = re.compile(r"PROXY (GET|POST|CONNECT) (\S+) (\d{3})")

PAGINA_TRACKERS = """<!doctype html>
<html lang="es">
<head><meta charset="utf-8"><title>Trackers · página propia</title></head>
<body>
<h1>Página con recursos de tracker</h1>
<p>El recurso local se sirve desde paginas:8080; los recursos de tracker se
piden a dominios conocidos a través del proxy-sumidero local.</p>
<img src="http://paginas:8080/local.svg" width="20" height="20" alt="local">
<img src="http://www.google-analytics.com/collect?v=1&tid=UA-0-0&t=pageview" width="1" height="1" alt="tracker-analytics">
<img src="https://www.googletagmanager.com/gtag/js?id=G-TEST" width="1" height="1" alt="tracker-gtm">
<img src="https://doubleclick.net/pixel.gif" width="1" height="1" alt="tracker-doubleclick">
<img src="https://www.hotjar.com/script.js" width="1" height="1" alt="tracker-hotjar">
</body>
</html>
"""

PAGINA_HUELLA = """<!doctype html>
<html lang="es">
<head><meta charset="utf-8"><title>Huella · página propia</title></head>
<body><h1>Página de huella</h1><p>Lectura de navegador, canvas y audio.</p></body>
</html>
"""

SVG_LOCAL = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="20" height="20">'
    '<rect width="20" height="20" fill="#1f5f8b"/></svg>'
)

PANEL_PAGINAS = {
    "/trackers.html": ("text/html; charset=utf-8", PAGINA_TRACKERS),
    "/huella.html": ("text/html; charset=utf-8", PAGINA_HUELLA),
    "/local.svg": ("image/svg+xml", SVG_LOCAL),
}

CODIGO_PAGINAS = (
    "import http.server\n"
    "import socketserver\n"
    "import urllib.parse\n"
    f"PAGINAS = {PANEL_PAGINAS!r}\n"
    + r'''
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self, formato, *args):
        pass

    def do_GET(self):
        ruta = urllib.parse.urlsplit(self.path).path
        if ruta in PAGINAS:
            tipo, cuerpo = PAGINAS[ruta]
            datos = cuerpo.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", tipo)
            self.send_header("Content-Length", str(len(datos)))
            self.end_headers()
            self.wfile.write(datos)
        else:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

class Servidor(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True

print("PAGINAS escuchando en 8080", flush=True)
Servidor(("0.0.0.0", 8080), Handler).serve_forever()
'''
)

CODIGO_PROXY = r'''
import http.client
import http.server
import os
import socketserver
import urllib.parse

PERMITIDOS = {x.strip() for x in os.environ.get("PERMITIDOS", "").split(",") if x.strip()}

class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, formato, *args):
        pass

    def apuntar(self, metodo, hostpuerto, estado):
        print(f"PROXY {metodo} {hostpuerto} {estado}", flush=True)

    def do_GET(self):
        partes = urllib.parse.urlsplit(self.path)
        hostpuerto = partes.netloc
        if not hostpuerto:
            self.apuntar("GET", self.path, 400)
            self.send_error(400, "se espera una URL absoluta")
            return
        if hostpuerto not in PERMITIDOS:
            self.apuntar("GET", hostpuerto, 403)
            self.send_error(403, "host no permitido")
            return
        host, separador, puerto = hostpuerto.rpartition(":")
        if not separador:
            host, puerto = hostpuerto, 80
        try:
            conexion = http.client.HTTPConnection(host, int(puerto), timeout=10)
            destino = partes.path or "/"
            if partes.query:
                destino = f"{destino}?{partes.query}"
            conexion.request("GET", destino, headers={"Host": hostpuerto})
            respuesta = conexion.getresponse()
            cuerpo = respuesta.read()
        except OSError:
            self.apuntar("GET", hostpuerto, 502)
            self.send_error(502)
            return
        self.send_response(respuesta.status)
        self.send_header(
            "Content-Type", respuesta.getheader("Content-Type") or "application/octet-stream"
        )
        self.send_header("Content-Length", str(len(cuerpo)))
        self.end_headers()
        self.wfile.write(cuerpo)
        self.apuntar("GET", hostpuerto, respuesta.status)

    def do_CONNECT(self):
        hostpuerto = self.path
        if hostpuerto not in PERMITIDOS:
            self.apuntar("CONNECT", hostpuerto, 403)
            self.send_error(403, "host no permitido")
            return
        self.apuntar("CONNECT", hostpuerto, 403)
        self.send_error(403, "túnel no permitido")

    def do_POST(self):
        hostpuerto = urllib.parse.urlsplit(self.path).netloc or self.path
        self.apuntar("POST", hostpuerto, 403)
        self.send_error(403, "método no permitido")

class Servidor(socketserver.ThreadingMixIn, http.server.HTTPServer):
    allow_reuse_address = True
    daemon_threads = True

print(f"PROXY escuchando; permitidos={sorted(PERMITIDOS)}", flush=True)
Servidor(("0.0.0.0", 8080), Handler).serve_forever()
'''

EXPRESION_HUELLA = r"""
(async () => {
  const salida = {};
  try {
    salida.navegador = {
      user_agent: navigator.userAgent,
      plataforma: navigator.platform,
      idioma: navigator.language,
      idiomas: Array.from(navigator.languages || []),
      nucleos: navigator.hardwareConcurrency ?? null,
      memoria_gb: navigator.deviceMemory ?? null,
      fabricante: navigator.vendor ?? null,
      puntos_tactiles: navigator.maxTouchPoints ?? null,
      webdriver: navigator.webdriver ?? null,
      zona_horaria: Intl.DateTimeFormat().resolvedOptions().timeZone,
      pantalla: {
        ancho: screen.width,
        alto: screen.height,
        profundidad_color: screen.colorDepth
      }
    };
  } catch (e) {
    salida.navegador_error = String(e);
  }
  try {
    const c = document.createElement("canvas");
    c.width = 200;
    c.height = 60;
    const ctx = c.getContext("2d");
    ctx.fillStyle = "#f0f0f0";
    ctx.fillRect(0, 0, 200, 60);
    ctx.fillStyle = "#1f5f8b";
    ctx.font = "20px sans-serif";
    ctx.fillText("Obscura huella", 10, 35);
    salida.canvas_data_url = c.toDataURL("image/png");
  } catch (e) {
    salida.canvas_error = String(e);
  }
  try {
    const OAC = window.OfflineAudioContext || window.webkitOfflineAudioContext;
    const ac = new OAC(1, 44100, 44100);
    const osc = ac.createOscillator();
    osc.type = "triangle";
    osc.frequency.value = 10000;
    const comp = ac.createDynamicsCompressor();
    osc.connect(comp);
    comp.connect(ac.destination);
    osc.start(0);
    const buf = await ac.startRendering();
    const arr = buf.getChannelData(0);
    let suma = 0;
    for (let i = 0; i < arr.length; i += 500) {
      suma += arr[i] * (i + 1);
    }
    salida.audio = {
      suma: suma,
      primera_muestra: arr[0],
      ultima_muestra: arr[arr.length - 1],
      longitud_muestras: arr.length
    };
  } catch (e) {
    salida.audio_error = String(e);
  }
  return JSON.stringify(salida);
})()
"""


class ClienteMcpStealth(ClienteMcp):
    """Cliente MCP por stdio con `--stealth` y proxy opcionales.

    Duplica la construcción de `docker run` de `agente_mcp.ClienteMcp` para
    no modificar `agente_mcp.py` (su SHA256 está fijado en `agente.jsonl`).
    Cualquier endurecimiento futuro del cliente base debe coordinarse.
    """

    def __init__(
        self,
        obscura_dir: Path,
        red: str,
        nombre: str,
        *,
        stealth: bool = False,
        proxy: str | None = None,
    ) -> None:
        self.nombre = nombre
        self.siguiente_id = 0
        self.buffer = b""
        self.errores = tempfile.TemporaryFile()
        comando = [
            "docker",
            "run",
            "--rm",
            "-i",
            "--name",
            nombre,
            "--network",
            red,
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            "256",
            "--memory",
            "512m",
            "--user",
            "65532:65532",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,noexec,size=64m,uid=65532,gid=65532,mode=1777",
            "--tmpfs",
            "/var/lib/obscura:rw,nosuid,nodev,noexec,size=128m,uid=65532,gid=65532,mode=0700",
            "-e",
            "HOME=/tmp",
            "--mount",
            f"type=bind,src={obscura_dir},dst=/opt/obscura,readonly",
            "--entrypoint",
            "/opt/obscura/obscura",
            IMAGEN_DISTROLESS,
        ]
        if stealth:
            comando.append("--stealth")
        comando.extend(["mcp", "--allow-private-network"])
        if proxy is not None:
            comando.extend(["--proxy", proxy])
        try:
            self.proceso = subprocess.Popen(
                comando,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=self.errores,
                bufsize=0,
            )
        except OSError as error:
            self.errores.close()
            raise ErrorMcp(f"docker run: {redactar(str(error))}") from error
        try:
            self.inicializacion = self._inicializar()
        except Exception:
            self.cerrar()
            raise


def leer_logs(nombre: str) -> str:
    proceso = ejecutar_docker(["logs", nombre], timeout=TIMEOUT_COMANDO)
    texto = (proceso.stdout or "") + (proceso.stderr or "")
    return sanitizar_texto(texto)


def esperar_log(nombre: str, marca: str) -> None:
    limite = time.monotonic() + TIMEOUT_ESPERA
    while time.monotonic() < limite:
        if marca in leer_logs(nombre):
            return
        time.sleep(0.2)
    raise ErrorMcp(f"el contenedor {nombre} no mostró {marca!r} en {TIMEOUT_ESPERA} s")


def arrancar_paginas_propias(red: str, nombre: str) -> None:
    comprobar_docker(
        [
            "run",
            "-d",
            "--name",
            nombre,
            "--network",
            red,
            "--network-alias",
            "paginas",
            "--read-only",
            "--user",
            "65532:65532",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            "64",
            "--memory",
            "128m",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,noexec,size=16m,uid=65532,gid=65532,mode=1777",
            IMAGEN_PAGINAS,
            "python3",
            "-u",
            "-c",
            CODIGO_PAGINAS,
        ],
        timeout=60,
    )
    esperar_log(nombre, "PAGINAS escuchando en 8080")


def arrancar_proxy_sumidero(red: str, nombre: str) -> None:
    comprobar_docker(
        [
            "run",
            "-d",
            "--name",
            nombre,
            "--network",
            red,
            "--network-alias",
            "sumidero",
            "--read-only",
            "--user",
            "65532:65532",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            "64",
            "--memory",
            "128m",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,noexec,size=16m,uid=65532,gid=65532,mode=1777",
            "-e",
            f"PERMITIDOS={PROXY_PERMITIDOS}",
            IMAGEN_PAGINAS,
            "python3",
            "-u",
            "-c",
            CODIGO_PROXY,
        ],
        timeout=60,
    )
    esperar_log(nombre, "PROXY escuchando")


def ejecutar_turno(
    cliente: ClienteMcp,
    turnos: list[dict],
    herramienta: str,
    argumentos: dict,
) -> str:
    inicio = time.perf_counter()
    registro = {
        "turno": len(turnos) + 1,
        "herramienta": herramienta,
        "argumentos": argumentos,
        "ok": False,
        "duracion_ms": None,
        "resultado": None,
        "error": None,
    }
    try:
        respuesta = cliente.llamar_herramienta(herramienta, argumentos)
    except Exception as error:
        registro["duracion_ms"] = round(
            (time.perf_counter() - inicio) * 1000, 3
        )
        registro["error"] = redactar(sanitizar_texto(str(error)))
        turnos.append(registro)
        raise ErrorMcp(f"{herramienta} falló: {registro['error']}") from error
    registro["duracion_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
    registro["ok"] = True
    registro["resultado"] = sanitizar_texto(respuesta["texto"])[:500]
    turnos.append(registro)
    return respuesta["texto"]


def parsear_proxy(texto: str) -> dict:
    conteo: Counter[tuple[str, str, int]] = Counter()
    for metodo, destino, estado in PATRON_PROXY.findall(texto):
        conteo[(metodo, destino, int(estado))] += 1
    peticiones = [
        {
            "metodo": metodo,
            "destino": destino,
            "estado": estado,
            "peticiones": total,
        }
        for (metodo, destino, estado), total in sorted(conteo.items())
    ]
    permitidas = [
        p
        for p in peticiones
        if p["destino"] == PROXY_PERMITIDOS and p["estado"] == 200
    ]
    no_permitidas = [
        p
        for p in peticiones
        if not (p["destino"] == PROXY_PERMITIDOS and p["estado"] == 200)
    ]
    return {
        "peticiones": peticiones,
        "peticiones_permitidas": sum(p["peticiones"] for p in permitidas),
        "peticiones_no_permitidas": sum(
            p["peticiones"] for p in no_permitidas
        ),
        "destinos_no_permitidos": sorted(
            {p["destino"] for p in no_permitidas}
        ),
        "logs": texto[:2000],
    }


def ejecutar_arm_tracker(
    brazo: str,
    stealth: bool,
    obscura_dir: Path,
    red: str,
    nombre_proxy: str,
    nombre_cliente: str,
) -> dict:
    registro = {
        "brazo": brazo,
        "motor": (
            "Obscura v0.2.9 con --stealth"
            if stealth
            else "Obscura v0.2.9 sin --stealth"
        ),
        "comando_mcp": (
            ["obscura"]
            + (["--stealth"] if stealth else [])
            + [
                "mcp",
                "--allow-private-network",
                "--proxy",
                "http://sumidero:8080",
            ]
        ),
        "fecha_utc": ahora_utc(),
        "url": URL_TRACKERS,
        "servidor_mcp": None,
        "turnos": [],
        "peticiones_red": [],
        "hosts_vistos_por_navegador": [],
        "proxy": None,
        "exito": False,
        "error": None,
    }
    cliente = None
    try:
        arrancar_proxy_sumidero(red, nombre_proxy)
        cliente = ClienteMcpStealth(
            obscura_dir,
            red,
            nombre_cliente,
            stealth=stealth,
            proxy="http://sumidero:8080",
        )
        registro["servidor_mcp"] = cliente.inicializacion
        ejecutar_turno(
            cliente,
            registro["turnos"],
            "browser_navigate",
            {"url": URL_TRACKERS, "waitUntil": "networkidle0"},
        )
        texto_red = ejecutar_turno(
            cliente,
            registro["turnos"],
            "browser_network_requests",
            {},
        )
        peticiones, hosts = parsear_red(sanitizar_texto(texto_red))
        registro["peticiones_red"] = peticiones
        registro["hosts_vistos_por_navegador"] = hosts
        registro["proxy"] = parsear_proxy(leer_logs(nombre_proxy))
        registro["exito"] = bool(
            registro["turnos"]
            and all(turno.get("ok") for turno in registro["turnos"])
            and registro["proxy"] is not None
        )
    except Exception as error:
        registro["error"] = redactar(sanitizar_texto(str(error)))
        if registro["proxy"] is None:
            try:
                registro["proxy"] = parsear_proxy(leer_logs(nombre_proxy))
            except Exception:
                pass
    finally:
        if cliente is not None:
            try:
                cliente.cerrar()
            except Exception:
                pass
        detener_contenedor(nombre_proxy)
    return registro


def ejecutar_sesion_huella(
    numero: int,
    obscura_dir: Path,
    red: str,
    nombre_cliente: str,
) -> dict:
    registro = {
        "sesion": numero,
        "brazo": "B",
        "motor": "Obscura v0.2.9 con --stealth",
        "comando_mcp": [
            "obscura",
            "--stealth",
            "mcp",
            "--allow-private-network",
        ],
        "fecha_utc": ahora_utc(),
        "url": URL_HUELLA,
        "servidor_mcp": None,
        "turnos": [],
        "navegador": None,
        "canvas": None,
        "audio": None,
        "exito": False,
        "error": None,
    }
    cliente = None
    try:
        cliente = ClienteMcpStealth(
            obscura_dir,
            red,
            nombre_cliente,
            stealth=True,
        )
        registro["servidor_mcp"] = cliente.inicializacion
        ejecutar_turno(
            cliente,
            registro["turnos"],
            "browser_navigate",
            {"url": URL_HUELLA, "waitUntil": "load"},
        )
        texto_huella = ejecutar_turno(
            cliente,
            registro["turnos"],
            "browser_evaluate",
            {"expression": EXPRESION_HUELLA, "timeoutMs": 10000},
        )
        datos = json.loads(texto_huella)
        if not isinstance(datos, dict):
            raise ErrorMcp("browser_evaluate no devolvió un objeto de huella")
        navegador = datos.get("navegador")
        registro["navegador"] = (
            navegador if isinstance(navegador, dict) else None
        )
        if not isinstance(navegador, dict):
            registro["navegador_error"] = datos.get("navegador_error")
        canvas_raw = datos.get("canvas_data_url")
        if isinstance(canvas_raw, str):
            registro["canvas"] = {
                "sha256_data_url": hashlib.sha256(
                    canvas_raw.encode("utf-8")
                ).hexdigest(),
                "longitud_data_url": len(canvas_raw),
                "prefijo_data_url": canvas_raw[:48],
                "mime": "image/png",
                "error": None,
            }
        else:
            registro["canvas"] = {
                "sha256_data_url": None,
                "longitud_data_url": None,
                "prefijo_data_url": None,
                "mime": None,
                "error": datos.get("canvas_error"),
            }
        audio = datos.get("audio")
        if isinstance(audio, dict):
            registro["audio"] = {
                "suma": audio.get("suma"),
                "primera_muestra": audio.get("primera_muestra"),
                "ultima_muestra": audio.get("ultima_muestra"),
                "longitud_muestras": audio.get("longitud_muestras"),
                "error": None,
            }
        else:
            registro["audio"] = {
                "suma": None,
                "primera_muestra": None,
                "ultima_muestra": None,
                "longitud_muestras": None,
                "error": datos.get("audio_error"),
            }
        registro["exito"] = bool(
            isinstance(registro["navegador"], dict)
            and registro["canvas"].get("sha256_data_url")
            and registro["audio"].get("suma") is not None
        )
        if not registro["exito"]:
            registro["error"] = (
                "la sesión no devolvió valores completos de navegador, canvas y audio"
            )
    except Exception as error:
        registro["error"] = redactar(sanitizar_texto(str(error)))
    finally:
        if cliente is not None:
            try:
                cliente.cerrar()
            except Exception:
                pass
    return registro


def comparar_huella(sesiones: list[dict]) -> dict:
    if len(sesiones) != 2:
        return {"exito": False, "error": "se esperaban dos sesiones"}
    s1, s2 = sesiones
    nav1 = s1.get("navegador") or {}
    nav2 = s2.get("navegador") or {}
    campos = sorted(set(nav1) | set(nav2))
    distintos = [campo for campo in campos if nav1.get(campo) != nav2.get(campo)]
    canvas1 = s1.get("canvas") or {}
    canvas2 = s2.get("canvas") or {}
    audio1 = s1.get("audio") or {}
    audio2 = s2.get("audio") or {}
    navegador_igual = bool(campos and not distintos)
    canvas_igual = bool(
        canvas1.get("sha256_data_url")
        and canvas1.get("sha256_data_url") == canvas2.get("sha256_data_url")
    )
    audio_igual = bool(
        audio1.get("suma") is not None and audio1 == audio2
    )
    return {
        "navegador_igual": navegador_igual,
        "navegador_campos_distintos": distintos,
        "canvas_igual": canvas_igual,
        "audio_igual": audio_igual,
        "alguna_senal_cambia": not (
            navegador_igual and canvas_igual and audio_igual
        ),
        "exito": bool(s1.get("exito") and s2.get("exito")),
    }


def inspeccionar_red(red: str) -> dict:
    proceso = ejecutar_docker(
        [
            "network",
            "inspect",
            "-f",
            '{{.Internal}} {{index .Options "com.docker.network.bridge.gateway_mode_ipv4"}}',
            red,
        ],
        timeout=TIMEOUT_COMANDO,
    )
    if proceso.returncode != 0:
        raise ErrorMcp(
            "no se pudo inspeccionar la red aislada: "
            + redactar((proceso.stderr or proceso.stdout).strip())
        )
    partes = proceso.stdout.strip().split()
    return {
        "internal": bool(partes and partes[0] == "true"),
        "gateway_mode_ipv4": partes[1] if len(partes) > 1 else "",
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Mide bloqueo de trackers A/B y huella entre sesiones B de "
            "Obscura con el cliente MCP directo."
        )
    )
    parser.add_argument(
        "--obscura-dir",
        default=os.environ.get("OBSCURA_DIR"),
        help="directorio con obscura y obscura-worker (o variable OBSCURA_DIR)",
    )
    parser.add_argument(
        "--salida",
        default=str(SALIDA_POR_DEFECTO),
        help="archivo JSON de salida",
    )
    args = parser.parse_args()

    if not args.obscura_dir:
        parser.error("falta --obscura-dir o OBSCURA_DIR")
    if shutil.which("docker") is None:
        parser.error("falta docker en el PATH")
    obscura_dir = Path(args.obscura_dir).resolve()
    hashes = verificar_binarios(obscura_dir)
    hash_medicion = sha256_archivo(Path(__file__).resolve())
    hash_agente = sha256_archivo(
        Path(__file__).resolve().parent / "agente_mcp.py"
    )
    hash_frontera = sha256_archivo(
        Path(__file__).resolve().parent / "medir_frontera.py"
    )

    sufijo = uuid.uuid4().hex[:8]
    red = f"obscura-stealth-red-{sufijo}"
    nombre_paginas = f"obscura-stealth-pag-{sufijo}"
    nombre_proxy_a = f"obscura-stealth-proxy-a-{sufijo}"
    nombre_proxy_b = f"obscura-stealth-proxy-b-{sufijo}"
    nombre_cliente_a = f"obscura-stealth-mcp-a-{sufijo}"
    nombre_cliente_b = f"obscura-stealth-mcp-b-{sufijo}"
    nombre_huella_1 = f"obscura-stealth-mcp-h1-{sufijo}"
    nombre_huella_2 = f"obscura-stealth-mcp-h2-{sufijo}"
    nombres_contenedores = [
        nombre_paginas,
        nombre_proxy_a,
        nombre_proxy_b,
        nombre_cliente_a,
        nombre_cliente_b,
        nombre_huella_1,
        nombre_huella_2,
    ]
    red_aislada: dict = {}
    brazo_a: dict = {}
    brazo_b: dict = {}
    sesiones: list[dict] = []
    try:
        for nombre in nombres_contenedores:
            detener_contenedor(nombre)
        comprobar_docker(
            [
                "network",
                "create",
                "--internal",
                "--opt",
                "com.docker.network.bridge.gateway_mode_ipv4=isolated",
                red,
            ]
        )
        red_aislada = inspeccionar_red(red)
        arrancar_paginas_propias(red, nombre_paginas)
        brazo_a = ejecutar_arm_tracker(
            "A",
            False,
            obscura_dir,
            red,
            nombre_proxy_a,
            nombre_cliente_a,
        )
        brazo_b = ejecutar_arm_tracker(
            "B",
            True,
            obscura_dir,
            red,
            nombre_proxy_b,
            nombre_cliente_b,
        )
        for numero, nombre in ((1, nombre_huella_1), (2, nombre_huella_2)):
            sesiones.append(
                ejecutar_sesion_huella(
                    numero, obscura_dir, red, nombre
                )
            )
        print(
            "trackers: "
            f"A_no_permitidas={brazo_a.get('proxy', {}).get('peticiones_no_permitidas')}, "
            f"B_no_permitidas={brazo_b.get('proxy', {}).get('peticiones_no_permitidas')}"
        )
        print(
            "huella: "
            f"sesiones_ok={sum(1 for s in sesiones if s['exito'])}/2"
        )
    finally:
        for nombre in nombres_contenedores:
            detener_contenedor(nombre)
        try:
            ejecutar_docker(["network", "rm", red], timeout=20)
        except Exception:
            pass

    proxy_a = brazo_a.get("proxy") or {}
    proxy_b = brazo_b.get("proxy") or {}
    peticiones_a = int(proxy_a.get("peticiones_no_permitidas") or 0)
    peticiones_b = int(proxy_b.get("peticiones_no_permitidas") or 0)
    hosts_b = set(brazo_b.get("hosts_vistos_por_navegador") or [])
    dominios_vistos_b = sorted(set(DOMINIOS_TRACKER) & hosts_b)
    b_intento_los_cuatro = set(DOMINIOS_TRACKER).issubset(hosts_b)
    comparacion_trackers = {
        "peticiones_no_permitidas_a": peticiones_a,
        "peticiones_no_permitidas_b": peticiones_b,
        "bloqueadas_por_stealth": max(0, peticiones_a - peticiones_b),
        "b_vio_los_dominios_tracker": dominios_vistos_b,
        "b_intento_los_cuatro_dominios": b_intento_los_cuatro,
        "exito": bool(
            brazo_a.get("exito")
            and brazo_b.get("exito")
            and peticiones_a > 0
            and peticiones_b == 0
            and b_intento_los_cuatro
        ),
    }
    comparacion_huella = comparar_huella(sesiones)
    red_ok = bool(
        red_aislada.get("internal") is True
        and red_aislada.get("gateway_mode_ipv4") == "isolated"
    )
    exito = bool(
        red_ok
        and comparacion_trackers["exito"]
        and comparacion_huella["exito"]
    )
    registro_final = {
        "experimento": EXPERIMENTO,
        "fase": FASE,
        "bloque": BLOQUE,
        "estado_resultado": ESTADO,
        "motivo_estado": MOTIVO_ESTADO,
        "fecha_utc": ahora_utc(),
        "objetivo": (
            "Comparar A/B el bloqueo de trackers a través de un "
            "proxy-sumidero local y comparar navegador, canvas y audio en "
            "dos sesiones B de Obscura con --stealth."
        ),
        "cliente": {
            "script": "scripts/obscura/medir_stealth.py",
            "sha256": hash_medicion,
            "modulo_mcp": {
                "script": "scripts/obscura/agente_mcp.py",
                "sha256": hash_agente,
            },
            "modulo_frontera": {
                "script": "scripts/obscura/medir_frontera.py",
                "sha256": hash_frontera,
            },
        },
        "obscura": {
            "release": "v0.2.9",
            "binario_sha256": hashes["obscura"],
            "worker_sha256": hashes["obscura-worker"],
            "imagen": IMAGEN_DISTROLESS,
            "imagen_auxiliar": IMAGEN_PAGINAS,
            "transporte": "stdio",
            "contencion": (
                "red interna aislada con gateway_mode_ipv4=isolated, sin "
                "salida a Internet ni al host; servidor de páginas propio y "
                "proxy-sumidero local con allowlist paginas:8080; "
                "contenedores read-only, cap-drop ALL, no-new-privileges, "
                "uid/gid 65532 y tmpfs; sin tráfico a trackers reales"
            ),
        },
        "red": {
            "nombre": "red interna aislada con gateway aislado",
            **red_aislada,
        },
        "trackers": {
            "url": URL_TRACKERS,
            "dominios_tracker": DOMINIOS_TRACKER,
            "proxy_permitidos": PROXY_PERMITIDOS,
            "brazo_a": brazo_a,
            "brazo_b": brazo_b,
            "comparacion": comparacion_trackers,
        },
        "huella": {
            "url": URL_HUELLA,
            "sesiones": sesiones,
            "comparacion": comparacion_huella,
        },
        "resumen": {
            "trackers_no_permitidos_a": peticiones_a,
            "trackers_no_permitidos_b": peticiones_b,
            "bloqueadas_por_stealth": comparacion_trackers[
                "bloqueadas_por_stealth"
            ],
            "b_intento_los_cuatro_dominios": comparacion_trackers[
                "b_intento_los_cuatro_dominios"
            ],
            "navegador_campos_distintos": comparacion_huella.get(
                "navegador_campos_distintos", []
            ),
            "canvas_igual": comparacion_huella.get("canvas_igual"),
            "audio_igual": comparacion_huella.get("audio_igual"),
            "exito": exito,
        },
        "exito": exito,
    }
    escribir_json(Path(args.salida), registro_final)
    print(
        f"escrito: {args.salida} (exito={exito}, "
        f"trackers={comparacion_trackers['exito']}, "
        f"huella={comparacion_huella['exito']})"
    )
    return 0 if exito else 1


if __name__ == "__main__":
    sys.exit(main())

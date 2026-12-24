#!/usr/bin/env python3
"""Frontera de datos y búsqueda web opcional de Obscura (fase 3a).

Mide con el cliente MCP directo sin modelo dos cosas:

1. Una tarea de lectura sobre la página estática propia en los brazos A
   (Obscura v0.2.9 sin `--stealth`) y B (con `--stealth`), en una red interna
   aislada sin salida a Internet: registra las peticiones de red que ve
   `browser_network_requests`, los hosts contactados y los puertos TCP en
   escucha del espacio de red del contenedor MCP leídos desde
   `/proc/<pid>/net/tcp` y `/proc/<pid>/net/tcp6` (no hay `ss` en la imagen
   distroless). Solo se publican direcciones de loopback; cualquier otra se
   sustituye por un marcador.
2. El catálogo MCP con `OBSCURA_WEB_SEARCH` ausente y con
   `OBSCURA_WEB_SEARCH=keenable`, y una consulta de prueba sin datos
   personales con `web_search`. La consulta se lanza en la red aislada, de
   modo que no hay tráfico efectivo a terceros; se registra el destino que
   aparece en el error de la herramienta.

Escribe un único objeto JSON en `datos/frontera.json`.

Uso desde la raíz del clon:
    OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \\
        python3 scripts/obscura/medir_frontera.py

Variables y opciones:
    OBSCURA_DIR        directorio con los binarios verificados de Obscura v0.2.9
    --salida RUTA      JSON de salida (por defecto el `datos/frontera.json` del experimento)
    --paginas-dir DIR  directorio del set de páginas propio
"""

from __future__ import annotations

import argparse
import ipaddress
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agente_mcp import (  # noqa: E402
    HERRAMIENTAS_JUEGO,
    IMAGEN_DISTROLESS,
    PRESUPUESTO_TURNOS,
    TIMEOUT_COMANDO,
    ClienteMcp,
    ErrorMcp,
    ahora_utc,
    arrancar_paginas,
    comprobar_docker,
    detener_contenedor,
    ejecutar_docker,
    redactar,
    registrar_turno,
    sha256_archivo,
    verificar_binarios,
)

RAIZ = Path(__file__).resolve().parents[2]
SALIDA_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/frontera.json"
)
PAGINAS_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/set-prueba/paginas"
)
EXPERIMENTO = "2026-12-21-navegador-agente-obscura"
FASE = "3a"
BLOQUE = "2026-12-24-1"
ESTADO = "Parcial"
MOTIVO_ESTADO = (
    "Medición de un solo bloque (2026-12-24-1) y cliente directo sin modelo: "
    "registra hosts, puertos en escucha y el destino de la búsqueda web "
    "opcional; no mide el comportamiento de un modelo local."
)

URL_LECTURA = "http://paginas:8080/estatica.html"
ARCHIVO_LECTURA = "estatica.html"
TEXTO_ESPERADO = "Cuaderno de campo: lectura estática"
MAX_CHARS = 4000
TEXTO_RED_MAX = 2000
CONSULTA_PRUEBA = "prueba sintetica sin datos personales"
MAX_RESULTADOS = 2
UID_OBSCURA = 65532
PATRON_RED = re.compile(
    r"^\[(?P<estado>\d+)\]\s+(?P<metodo>[A-Z]+)\s+(?P<url>\S+)"
    r"(?:\s+\((?P<bytes>\d+)B\))?$"
)
PATRON_URL = re.compile(r"https?://[^\s)'\"]+")
PATRON_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")


class ClienteMcpFrontera(ClienteMcp):
    """Cliente MCP por stdio con opciones de brazo y entorno seleccionables.

    Se duplica la construcción de `docker run` de `agente_mcp.ClienteMcp`
    para no modificar `agente_mcp.py` en esta fase: su SHA256 está fijado en
    `datos/agente.jsonl`. Cualquier endurecimiento futuro del cliente base
    debe coordinarse con ese artefacto y trasladarse aquí.
    """

    def __init__(
        self,
        obscura_dir: Path,
        red: str,
        nombre: str,
        *,
        stealth: bool = False,
        web_search: str | None = None,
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
        ]
        if web_search is not None:
            comando.extend(["-e", f"OBSCURA_WEB_SEARCH={web_search}"])
        comando.extend(
            [
                "--mount",
                f"type=bind,src={obscura_dir},dst=/opt/obscura,readonly",
                "--entrypoint",
                "/opt/obscura/obscura",
                IMAGEN_DISTROLESS,
            ]
        )
        if stealth:
            comando.append("--stealth")
        comando.extend(["mcp", "--allow-private-network"])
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
            raise ErrorMcp(f"docker run: {redactar(error)}") from error
        try:
            self.inicializacion = self._inicializar()
        except Exception:
            self.cerrar()
            raise


def nombres_herramientas(cliente: ClienteMcp) -> list[str]:
    respuesta = cliente.peticion("tools/list", {})
    herramientas = respuesta.get("result", {}).get("tools")
    if not isinstance(herramientas, list):
        raise ErrorMcp("tools/list no devolvió una lista de herramientas")
    return sorted(
        str(herramienta["name"])
        for herramienta in herramientas
        if isinstance(herramienta, dict) and herramienta.get("name")
    )


def pid_contenedor(nombre: str) -> int:
    proceso = ejecutar_docker(
        ["inspect", "-f", "{{.State.Pid}}", nombre], timeout=TIMEOUT_COMANDO
    )
    if proceso.returncode != 0:
        raise ErrorMcp(
            "docker inspect falló: "
            + redactar((proceso.stderr or proceso.stdout).strip())
        )
    valor = proceso.stdout.strip()
    if not valor.isdigit() or int(valor) <= 0:
        raise ErrorMcp(f"PID de contenedor no válido: {valor!r}")
    return int(valor)


def decodificar_ipv4(hexadecimal: str) -> str:
    crudo = bytes.fromhex(hexadecimal)
    return ".".join(str(byte) for byte in reversed(crudo))


def decodificar_ipv6(hexadecimal: str) -> str:
    crudo = bytes.fromhex(hexadecimal)
    ordenado = bytearray()
    for inicio in range(0, 16, 4):
        ordenado.extend(reversed(crudo[inicio : inicio + 4]))
    return socket.inet_ntop(socket.AF_INET6, bytes(ordenado))


def direccion_publicable(ip: str) -> str:
    if ip.startswith("127.") or ip == "::1":
        return ip
    return "<direccion-interna>"


def es_ip_no_publicable(valor: str) -> bool:
    try:
        ip = ipaddress.ip_address(valor)
    except ValueError:
        return False
    return not ip.is_loopback


def sanitizar_host(host: str | None) -> str | None:
    if not host:
        return host
    return "<direccion-interna>" if es_ip_no_publicable(host) else host


def sanitizar_url(url: str) -> str:
    try:
        partes = urlsplit(url)
        hostname = partes.hostname
    except ValueError:
        return "<url-no-valida>"
    if not hostname or not es_ip_no_publicable(hostname):
        return url
    try:
        puerto = partes.port
    except ValueError:
        puerto = None
    netloc = "<direccion-interna>"
    if puerto is not None:
        netloc += f":{puerto}"
    return urlunsplit(
        (partes.scheme, netloc, partes.path, partes.query, partes.fragment)
    )


def sanitizar_texto(texto: str) -> str:
    saneado = PATRON_URL.sub(lambda m: sanitizar_url(m.group(0)), texto)

    def _ip(m: re.Match[str]) -> str:
        valor = m.group(0)
        return "<direccion-interna>" if es_ip_no_publicable(valor) else valor

    return PATRON_IPV4.sub(_ip, saneado)


def parsear_tcp(contenido: str, protocolo: str) -> list[dict]:
    sockets: list[dict] = []
    for linea in contenido.splitlines()[1:]:
        partes = linea.split()
        if len(partes) < 10:
            continue
        if partes[3] != "0A":
            continue
        try:
            direccion_hex, puerto_hex = partes[1].rsplit(":", 1)
            puerto = int(puerto_hex, 16)
            uid = int(partes[7])
            if protocolo == "tcp":
                ip = decodificar_ipv4(direccion_hex)
            else:
                ip = decodificar_ipv6(direccion_hex)
        except ValueError:
            continue
        sockets.append(
            {
                "protocolo": protocolo,
                "direccion": direccion_publicable(ip),
                "puerto": puerto,
                "estado": "LISTEN",
                "uid": uid,
                "pertenece_a_obscura": uid == UID_OBSCURA,
            }
        )
    return sockets


def leer_puertos_escucha(nombre_contenedor: str) -> list[dict]:
    pid = pid_contenedor(nombre_contenedor)
    sockets: list[dict] = []
    for protocolo in ("tcp", "tcp6"):
        ruta = Path(f"/proc/{pid}/net/{protocolo}")
        try:
            contenido = ruta.read_text(encoding="ascii", errors="replace")
        except OSError as error:
            raise ErrorMcp(
                f"no se pudo leer {protocolo} del contenedor: {redactar(error)}"
            ) from error
        sockets.extend(parsear_tcp(contenido, protocolo))
    sockets.sort(key=lambda item: (item["protocolo"], item["puerto"]))
    return sockets


def parsear_red(texto: str) -> tuple[list[dict], list[str]]:
    peticiones: list[dict] = []
    hosts: set[str] = set()
    for linea in texto.splitlines():
        coincidencia = PATRON_RED.match(linea.strip())
        if not coincidencia:
            continue
        url_cruda = coincidencia.group("url")
        url = sanitizar_url(url_cruda)
        partes = urlsplit(url)
        host = partes.netloc or "<sin-host>"
        peticion = {
            "estado_http": int(coincidencia.group("estado")),
            "metodo": coincidencia.group("metodo"),
            "url": url,
            "host": host,
            "bytes": (
                int(coincidencia.group("bytes"))
                if coincidencia.group("bytes") is not None
                else None
            ),
        }
        peticiones.append(peticion)
        hosts.add(host)
    return peticiones, sorted(hosts)


def ejecutar_lectura(
    brazo: str,
    stealth: bool,
    obscura_dir: Path,
    red: str,
    sufijo: str,
    hashes_obscura: dict[str, str],
    hash_medicion: str,
    hash_agente: str,
    hash_pagina: str,
) -> dict:
    inicio = time.perf_counter()
    inicio_utc = ahora_utc()
    nombre_mcp = f"obscura-frontera-mcp-{sufijo}-{brazo.lower()}"
    comando = ["obscura"]
    if stealth:
        comando.append("--stealth")
    comando.extend(["mcp", "--allow-private-network"])
    registro = {
        "brazo": brazo,
        "motor": (
            "Obscura v0.2.9 con --stealth"
            if stealth
            else "Obscura v0.2.9 sin --stealth"
        ),
        "comando_mcp": comando,
        "fecha_utc": inicio_utc,
        "tarea": "lectura",
        "enunciado": (
            "Navega a la página estática del set de pruebas, extrae su texto "
            "y registra los hosts y puertos observados."
        ),
        "url": URL_LECTURA,
        "presupuesto_turnos": PRESUPUESTO_TURNOS,
        "herramientas_juego": HERRAMIENTAS_JUEGO,
        "obscura": {
            "release": "v0.2.9",
            "binario_sha256": hashes_obscura["obscura"],
            "worker_sha256": hashes_obscura["obscura-worker"],
            "imagen": IMAGEN_DISTROLESS,
            "transporte": "stdio",
            "contencion": (
                "red interna aislada con gateway_mode_ipv4=isolated, sin "
                "salida a Internet ni al host; contenedor read-only, "
                "cap-drop ALL, no-new-privileges, "
                "uid/gid 65532, pids_limit 256, memory 512m y tmpfs para "
                "/tmp y /var/lib/obscura; página servida por contenedor "
                "read-only con alias paginas:8080"
            ),
        },
        "servidor_mcp": None,
        "turnos": [],
        "turnos_usados": 0,
        "red": {
            "herramienta": "browser_network_requests",
            "texto": "",
            "peticiones": [],
            "hosts": [],
        },
        "hosts": [],
        "hosts_inesperados": [],
        "puertos_en_escucha": [],
        "puertos_en_escucha_obscura": [],
        "texto_esperado_encontrado": False,
        "exito": False,
        "resultado": "fallida",
        "error": None,
        "duracion_ms": None,
    }
    cliente = None
    try:
        cliente = ClienteMcpFrontera(
            obscura_dir, red, nombre_mcp, stealth=stealth
        )
        registro["servidor_mcp"] = cliente.inicializacion
        registrar_turno(
            cliente,
            registro["turnos"],
            "browser_navigate",
            {"url": URL_LECTURA, "waitUntil": "load"},
        )
        markdown = registrar_turno(
            cliente,
            registro["turnos"],
            "browser_markdown",
            {"max_chars": MAX_CHARS},
        )
        respuesta_red = cliente.llamar_herramienta(
            "browser_network_requests", {}
        )
        texto_red = sanitizar_texto(respuesta_red["texto"])
        peticiones, hosts = parsear_red(texto_red)
        registro["red"] = {
            "herramienta": "browser_network_requests",
            "texto": texto_red[:TEXTO_RED_MAX],
            "peticiones": peticiones,
            "hosts": hosts,
        }
        registro["hosts"] = hosts
        registro["hosts_inesperados"] = sorted(
            set(hosts) - {"paginas:8080"}
        )
        puertos = leer_puertos_escucha(nombre_mcp)
        registro["puertos_en_escucha"] = puertos
        registro["puertos_en_escucha_obscura"] = [
            puerto for puerto in puertos if puerto["pertenece_a_obscura"]
        ]
        registro["texto_esperado_encontrado"] = TEXTO_ESPERADO in markdown
        exito = bool(
            registro["texto_esperado_encontrado"]
            and "paginas:8080" in hosts
            and not registro["hosts_inesperados"]
        )
        registro["exito"] = exito
        registro["resultado"] = "completada" if exito else "fallida"
        if not exito:
            registro["error"] = (
                "la lectura no encontró el texto esperado, no registró "
                "paginas:8080 o contactó un host inesperado"
            )
    except Exception as error:
        registro["exito"] = False
        registro["resultado"] = "fallida"
        registro["error"] = redactar(sanitizar_texto(str(error)))
    finally:
        if cliente is not None:
            try:
                cliente.cerrar()
            except Exception as error:
                if registro["error"] is None:
                    registro["error"] = redactar(sanitizar_texto(str(error)))
        registro["turnos_usados"] = len(registro["turnos"])
        registro["duracion_ms"] = round(
            (time.perf_counter() - inicio) * 1000, 3
        )
    return registro


def consultar_catalogo(
    obscura_dir: Path,
    red: str,
    nombre: str,
    web_search: str | None,
) -> tuple[list[str], dict]:
    cliente = ClienteMcpFrontera(
        obscura_dir, red, nombre, web_search=web_search
    )
    try:
        return nombres_herramientas(cliente), cliente.inicializacion
    finally:
        cliente.cerrar()


def _anotar_destino(llamada: dict, texto: str) -> None:
    urls = PATRON_URL.findall(texto)
    if not urls:
        return
    elegida = next(
        (
            url
            for url in urls
            if sanitizar_host(urlsplit(url).hostname) == "api.keenable.ai"
        ),
        urls[0],
    )
    partes = urlsplit(elegida)
    llamada["url_destino"] = sanitizar_url(elegida)
    llamada["destino"] = sanitizar_host(partes.hostname)


def ejecutar_busqueda_web(
    obscura_dir: Path,
    red: str,
    sufijo: str,
) -> dict:
    resultado = {
        "variable": "OBSCURA_WEB_SEARCH",
        "consulta": CONSULTA_PRUEBA,
        "max_resultados": MAX_RESULTADOS,
        "fecha_utc": ahora_utc(),
        "por_defecto": {
            "variable_definida": False,
            "valor": None,
            "servidor_mcp": None,
            "herramientas_disponibles": None,
            "web_search_presente": None,
            "error": None,
        },
        "activada": {
            "variable_definida": True,
            "valor": "keenable",
            "servidor_mcp": None,
            "herramientas_disponibles": None,
            "web_search_presente": None,
            "llamada": None,
            "error": None,
        },
        "destino": None,
        "url_destino": None,
        "nota": (
            "La consulta a web_search se ejecuta en la red interna aislada, "
            "sin salida a Internet ni al host; no llega tráfico a terceros. "
            "El destino se registra a partir del error devuelto por la "
            "herramienta."
        ),
        "exito": False,
    }
    try:
        nombres_defecto, inicializacion_defecto = consultar_catalogo(
            obscura_dir,
            red,
            f"obscura-frontera-busq-def-{sufijo}",
            None,
        )
        resultado["por_defecto"]["servidor_mcp"] = inicializacion_defecto
        resultado["por_defecto"]["herramientas_disponibles"] = len(
            nombres_defecto
        )
        resultado["por_defecto"]["web_search_presente"] = (
            "web_search" in nombres_defecto
        )
    except Exception as error:
        resultado["por_defecto"]["error"] = redactar(sanitizar_texto(str(error)))

    cliente = None
    try:
        cliente = ClienteMcpFrontera(
            obscura_dir,
            red,
            f"obscura-frontera-busq-act-{sufijo}",
            web_search="keenable",
        )
        resultado["activada"]["servidor_mcp"] = cliente.inicializacion
        nombres = nombres_herramientas(cliente)
        resultado["activada"]["herramientas_disponibles"] = len(nombres)
        resultado["activada"]["web_search_presente"] = "web_search" in nombres
        argumentos = {
            "query": CONSULTA_PRUEBA,
            "max_results": MAX_RESULTADOS,
        }
        llamada = {
            "herramienta": "web_search",
            "argumentos": argumentos,
            "is_error": None,
            "peticion_exitosa": False,
            "texto": None,
            "destino": None,
            "url_destino": None,
        }
        try:
            respuesta = cliente.peticion(
                "tools/call",
                {"name": "web_search", "arguments": argumentos},
            )
            cuerpo = respuesta.get("result")
            if not isinstance(cuerpo, dict):
                raise ErrorMcp("web_search no devolvió un objeto result")
            textos: list[str] = []
            contenido = cuerpo.get("content")
            if isinstance(contenido, list):
                for elemento in contenido:
                    if (
                        isinstance(elemento, dict)
                        and elemento.get("type") == "text"
                    ):
                        textos.append(str(elemento.get("text", "")))
            texto = "\n".join(textos)
            is_error = bool(cuerpo.get("isError"))
            llamada["is_error"] = is_error
            llamada["peticion_exitosa"] = not is_error
            llamada["texto"] = redactar(sanitizar_texto(texto))
            _anotar_destino(llamada, texto)
        except Exception as error:
            llamada["is_error"] = True
            texto_error = sanitizar_texto(str(error))
            llamada["texto"] = redactar(texto_error)
            _anotar_destino(llamada, texto_error)
        resultado["activada"]["llamada"] = llamada
        resultado["destino"] = llamada["destino"]
        resultado["url_destino"] = llamada["url_destino"]
    except Exception as error:
        resultado["activada"]["error"] = redactar(sanitizar_texto(str(error)))
    finally:
        if cliente is not None:
            try:
                cliente.cerrar()
            except Exception:
                pass

    resultado["exito"] = bool(
        resultado["por_defecto"]["web_search_presente"] is False
        and resultado["activada"]["web_search_presente"] is True
        and resultado["destino"] == "api.keenable.ai"
    )
    return resultado


def escribir_json(ruta: Path, objeto: dict) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    temporal = ruta.with_suffix(ruta.suffix + ".tmp")
    temporal.write_text(
        json.dumps(objeto, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    temporal.replace(ruta)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Mide la frontera de datos de una tarea de lectura y la "
            "búsqueda web opcional de Obscura."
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
    parser.add_argument(
        "--paginas-dir",
        default=str(PAGINAS_POR_DEFECTO),
        help="directorio del set de páginas propio",
    )
    args = parser.parse_args()

    if not args.obscura_dir:
        parser.error("falta --obscura-dir o OBSCURA_DIR")
    if shutil.which("docker") is None:
        parser.error("falta docker en el PATH")
    obscura_dir = Path(args.obscura_dir).resolve()
    paginas_dir = Path(args.paginas_dir).resolve()
    lectura = paginas_dir / ARCHIVO_LECTURA
    if not lectura.is_file():
        parser.error("no existe estatica.html en el directorio de páginas")
    hashes_obscura = verificar_binarios(obscura_dir)
    hash_medicion = sha256_archivo(Path(__file__).resolve())
    hash_agente = sha256_archivo(
        Path(__file__).resolve().parent / "agente_mcp.py"
    )
    hash_pagina = sha256_archivo(lectura)

    sufijo = uuid.uuid4().hex[:8]
    red = f"obscura-frontera-red-{sufijo}"
    nombre_paginas = f"obscura-frontera-pag-{sufijo}"
    brazos: list[dict] = []
    busqueda: dict
    red_aislada: dict = {}
    try:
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
        inspeccion = ejecutar_docker(
            [
                "network",
                "inspect",
                "-f",
                '{{.Internal}} {{index .Options "com.docker.network.bridge.gateway_mode_ipv4"}}',
                red,
            ],
            timeout=TIMEOUT_COMANDO,
        )
        if inspeccion.returncode != 0:
            raise ErrorMcp(
                "no se pudo inspeccionar la red aislada: "
                + redactar((inspeccion.stderr or inspeccion.stdout).strip())
            )
        evidencia_red = inspeccion.stdout.strip().split()
        red_aislada = {
            "internal": bool(evidencia_red and evidencia_red[0] == "true"),
            "gateway_mode_ipv4": (
                evidencia_red[1] if len(evidencia_red) > 1 else ""
            ),
        }
        arrancar_paginas(paginas_dir, red, nombre_paginas)
        for brazo, stealth in (("A", False), ("B", True)):
            registro = ejecutar_lectura(
                brazo,
                stealth,
                obscura_dir,
                red,
                sufijo,
                hashes_obscura,
                hash_medicion,
                hash_agente,
                hash_pagina,
            )
            brazos.append(registro)
            print(
                f"lectura {brazo}: {registro['resultado']} "
                f"(hosts={registro['hosts']}, "
                f"puertos_obscura={len(registro['puertos_en_escucha_obscura'])}, "
                f"escucha_total={len(registro['puertos_en_escucha'])})"
            )
        busqueda = ejecutar_busqueda_web(obscura_dir, red, sufijo)
        print(
            "web_search: "
            f"por_defecto={busqueda['por_defecto']['web_search_presente']}, "
            f"activada={busqueda['activada']['web_search_presente']}, "
            f"destino={busqueda['destino']}"
        )
    finally:
        detener_contenedor(nombre_paginas)
        try:
            ejecutar_docker(["network", "rm", red], timeout=20)
        except Exception:
            pass

    exito = bool(
        all(brazo["exito"] for brazo in brazos) and busqueda["exito"]
    )
    registro_final = {
        "experimento": EXPERIMENTO,
        "fase": FASE,
        "bloque": BLOQUE,
        "estado_resultado": ESTADO,
        "motivo_estado": MOTIVO_ESTADO,
        "fecha_utc": ahora_utc(),
        "objetivo": (
            "Registrar hosts y puertos de una tarea de lectura en los brazos "
            "A y B, y comprobar la ausencia y el destino de la búsqueda web "
            "opcional."
        ),
        "cliente": {
            "script": "scripts/obscura/medir_frontera.py",
            "sha256": hash_medicion,
            "modulo_mcp": {
                "script": "scripts/obscura/agente_mcp.py",
                "sha256": hash_agente,
            },
        },
        "paginas": {
            "url": URL_LECTURA,
            "archivo": ARCHIVO_LECTURA,
            "sha256": hash_pagina,
        },
        "red": {
            "nombre": "red interna aislada sin salida a Internet ni al host",
            **red_aislada,
        },
        "lectura": {
            "url": URL_LECTURA,
            "brazos": brazos,
            "nota_puertos": (
                "Los puertos en escucha se leen de /proc/<pid>/net/tcp y "
                "/proc/<pid>/net/tcp6 del contenedor MCP. En transporte "
                "stdio Obscura corre como uid 65532 y no abre puertos; "
                "cualquier socket LISTEN con uid 0 del espacio de red del "
                "contenedor se marca como ajeno a Obscura. Es una instantánea "
                "al final de la lectura: un puerto abierto durante la tarea y "
                "cerrado antes no aparecería."
            ),
        },
        "busqueda_web": busqueda,
        "resumen": {
            "hosts_por_brazo": {
                brazo["brazo"]: brazo["hosts"] for brazo in brazos
            },
            "puertos_en_escucha_obscura_por_brazo": {
                brazo["brazo"]: brazo["puertos_en_escucha_obscura"]
                for brazo in brazos
            },
            "web_search_ausente_por_defecto": busqueda["por_defecto"][
                "web_search_presente"
            ]
            is False,
            "web_search_presente_con_keenable": busqueda["activada"][
                "web_search_presente"
            ]
            is True,
            "destino_busqueda": busqueda["destino"],
            "exito": exito,
        },
        "exito": exito,
    }
    escribir_json(Path(args.salida), registro_final)
    print(
        f"escrito: {args.salida} (exito={exito}, "
        f"brazos={len(brazos)}, busqueda={busqueda['exito']})"
    )
    return 0 if exito else 1


if __name__ == "__main__":
    sys.exit(main())

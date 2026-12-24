#!/usr/bin/env python3
"""Pruebas del servidor MCP HTTP de Obscura (fase 3b).

Comprueba, dentro de una red interna aislada con gateway aislado, el bind por
defecto del servidor MCP HTTP de Obscura v0.2.9, el rechazo de un bind
alternativo sin token o con un token de menos de 32 bytes, la aceptación con
un token sintético de 32 bytes, el rechazo de un `Origin` no permitido y el
alcance desde otro contenedor aislado. No publica ningún puerto en el host ni
guarda el token en el artefacto.

Escribe el resultado en `datos/mcp-http.json`.

Uso desde la raíz del clon:
    OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \\
        python3 scripts/obscura/medir_mcp_http.py

Variables y opciones:
    OBSCURA_DIR        directorio con los binarios verificados de Obscura v0.2.9
    --salida RUTA      JSON de salida (por defecto el `datos/mcp-http.json` del experimento)
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agente_mcp import (  # noqa: E402
    IMAGEN_DISTROLESS,
    IMAGEN_PAGINAS,
    TIMEOUT_COMANDO,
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
    decodificar_ipv4,
    decodificar_ipv6,
    escribir_json,
    pid_contenedor,
    sanitizar_texto,
)

RAIZ = Path(__file__).resolve().parents[2]
SALIDA_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/mcp-http.json"
)
EXPERIMENTO = "2026-12-21-navegador-agente-obscura"
FASE = "3b"
BLOQUE = "2026-12-24-1"
ESTADO = "Parcial"
MOTIVO_ESTADO = (
    "Medición de un solo bloque (2026-12-24-1): valida las reglas de bind, "
    "token y Origin del MCP HTTP en red aislada, sin probar clientes MCP "
    "completos ni un modelo local."
)
TIMEOUT_ESPERA = 15
TOKEN_LARGO = "a" * 32
TOKEN_CORTO = "a" * 31
ORIGEN_PERMITIDO = "http://origen-permitido.example"
ORIGEN_NO_PERMITIDO = "http://origen-no-permitido.example"
SERVIDOR_ESPERADO = "obscura-mcp"

INICIALIZAR = json.dumps(
    {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "sonda-mcp-http", "version": "1"},
        },
    },
    ensure_ascii=False,
)

CODIGO_SONDA = """
import json
import os
import urllib.error
import urllib.request

sondas = json.loads(os.environ["SONDAS"])
token = os.environ.get("TOKEN")
resultados = []
for sonda in sondas:
    cabeceras = dict(sonda.get("headers", {}))
    if sonda.get("con_token") and token:
        cabeceras["Authorization"] = "Bearer " + token
    if sonda.get("origin"):
        cabeceras["Origin"] = sonda["origin"]
    cuerpo = sonda.get("body")
    datos = cuerpo.encode("utf-8") if cuerpo is not None else None
    peticion = urllib.request.Request(
        sonda["url"],
        headers=cabeceras,
        data=datos,
        method=sonda.get("method", "GET"),
    )
    item = {"nombre": sonda["nombre"]}
    try:
        with urllib.request.urlopen(peticion, timeout=4) as respuesta:
            item["http"] = respuesta.status
            item["cuerpo"] = respuesta.read().decode("utf-8", "replace")[:500]
            item["cabeceras"] = {
                k.lower(): v for k, v in respuesta.headers.items()
            }
    except urllib.error.HTTPError as error:
        item["http"] = error.code
        item["cuerpo"] = error.read().decode("utf-8", "replace")[:500]
        item["cabeceras"] = {k.lower(): v for k, v in error.headers.items()}
    except Exception as error:
        item["http"] = None
        item["error_tipo"] = type(error).__name__
        item["error"] = f"{type(error).__name__}: {error}"
    resultados.append(item)
print(json.dumps(resultados, ensure_ascii=False))
"""


def leer_puertos_escucha_mcp(nombre_contenedor: str) -> list[dict]:
    """Lee sockets LISTEN del contenedor conservando 0.0.0.0 y loopback."""
    pid = pid_contenedor(nombre_contenedor)
    sockets: list[dict] = []
    for protocolo in ("tcp", "tcp6"):
        ruta = Path(f"/proc/{pid}/net/{protocolo}")
        try:
            contenido = ruta.read_text(encoding="ascii", errors="replace")
        except OSError as error:
            raise ErrorMcp(
                f"no se pudo leer {protocolo} del contenedor: {redactar(str(error))}"
            ) from error
        for linea in contenido.splitlines()[1:]:
            partes = linea.split()
            if len(partes) < 10 or partes[3] != "0A":
                continue
            try:
                direccion_hex, puerto_hex = partes[1].rsplit(":", 1)
                puerto = int(puerto_hex, 16)
                uid = int(partes[7])
                ip = (
                    decodificar_ipv4(direccion_hex)
                    if protocolo == "tcp"
                    else decodificar_ipv6(direccion_hex)
                )
            except ValueError:
                continue
            if ip in ("0.0.0.0", "::") or ip.startswith("127.") or ip == "::1":
                direccion = ip
            else:
                direccion = "<direccion-interna>"
            sockets.append(
                {
                    "protocolo": protocolo,
                    "direccion": direccion,
                    "puerto": puerto,
                    "estado": "LISTEN",
                    "uid": uid,
                    "pertenece_a_obscura": uid == 65532,
                }
            )
    sockets.sort(key=lambda item: (item["protocolo"], item["puerto"]))
    return sockets


def crear_contenedor_mcp(
    nombre: str,
    red: str,
    obscura_dir: Path,
    *,
    host_alternativo: bool = False,
    token: str | None = None,
    origenes_permitidos: str | None = None,
) -> None:
    comando = [
        "run",
        "-d",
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
    if token is not None:
        comando.extend(["-e", f"OBSCURA_MCP_TOKEN={token}"])
    if origenes_permitidos is not None:
        comando.extend(
            ["-e", f"OBSCURA_MCP_ALLOWED_ORIGINS={origenes_permitidos}"]
        )
    comando.extend(
        [
            "--mount",
            f"type=bind,src={obscura_dir},dst=/opt/obscura,readonly",
            "--entrypoint",
            "/opt/obscura/obscura",
            IMAGEN_DISTROLESS,
            "mcp",
            "--http",
            "--allow-private-network",
        ]
    )
    if host_alternativo:
        comando.extend(["--host", "0.0.0.0"])
    comprobar_docker(comando, timeout=60)


def estado_contenedor(nombre: str) -> tuple[str, int | None]:
    proceso = ejecutar_docker(
        ["inspect", "-f", "{{.State.Status}} {{.State.ExitCode}}", nombre],
        timeout=TIMEOUT_COMANDO,
    )
    if proceso.returncode != 0:
        return "ausente", None
    partes = proceso.stdout.strip().split()
    if not partes:
        return "ausente", None
    codigo = None
    if len(partes) > 1 and partes[1].lstrip("-").isdigit():
        codigo = int(partes[1])
    return partes[0], codigo


def logs_contenedor(nombre: str) -> str:
    proceso = ejecutar_docker(["logs", nombre], timeout=TIMEOUT_COMANDO)
    texto = (proceso.stdout or "") + (proceso.stderr or "")
    return redactar(sanitizar_texto(texto.strip()))


def esperar_servidor(nombre: str) -> dict:
    limite = time.monotonic() + TIMEOUT_ESPERA
    while time.monotonic() < limite:
        estado, codigo = estado_contenedor(nombre)
        if estado == "running":
            puertos = [
                puerto
                for puerto in leer_puertos_escucha_mcp(nombre)
                if puerto["pertenece_a_obscura"]
            ]
            if puertos:
                return {
                    "estado": "running",
                    "codigo_salida": codigo,
                    "puertos_en_escucha_obscura": puertos,
                    "logs": logs_contenedor(nombre),
                }
        elif estado == "exited":
            return {
                "estado": "exited",
                "codigo_salida": codigo,
                "puertos_en_escucha_obscura": [],
                "logs": logs_contenedor(nombre),
            }
        time.sleep(0.2)
    raise ErrorMcp(f"el contenedor {nombre} no arrancó en {TIMEOUT_ESPERA} s")


def esperar_rechazo(nombre: str) -> dict:
    limite = time.monotonic() + TIMEOUT_ESPERA
    while time.monotonic() < limite:
        estado, codigo = estado_contenedor(nombre)
        if estado == "exited":
            return {
                "estado": "exited",
                "codigo_salida": codigo,
                "logs": logs_contenedor(nombre),
            }
        time.sleep(0.2)
    raise ErrorMcp(
        f"el contenedor {nombre} siguió en ejecución cuando debía rechazar la configuración"
    )


def sondear(
    red: str,
    destino: str,
    sondas: list[dict],
    *,
    token: str | None = None,
) -> list[dict]:
    comando = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--network",
        red,
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--pids-limit",
        "64",
        "--memory",
        "64m",
        "--user",
        "65532:65532",
        "--tmpfs",
        "/tmp:rw,nosuid,nodev,noexec,size=16m,uid=65532,gid=65532,mode=1777",
        "-e",
        "HOME=/tmp",
        "-e",
        f"DESTINO={destino}",
        "-e",
        f"SONDAS={json.dumps(sondas, ensure_ascii=False)}",
    ]
    if token is not None:
        comando.extend(["-e", f"TOKEN={token}"])
    comando.extend([IMAGEN_PAGINAS, "python3", "-"])
    try:
        proceso = subprocess.run(
            comando,
            input=CODIGO_SONDA,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ErrorMcp(f"docker run sonda: {redactar(str(error))}") from error
    if proceso.returncode != 0:
        raise ErrorMcp(
            "la sonda HTTP falló: "
            + redactar(
                sanitizar_texto((proceso.stderr or proceso.stdout).strip())
            )
        )
    lineas = [linea for linea in proceso.stdout.splitlines() if linea.strip()]
    if not lineas:
        raise ErrorMcp("la sonda HTTP no devolvió salida")
    try:
        resultados = json.loads(lineas[-1])
    except json.JSONDecodeError as error:
        raise ErrorMcp(
            "salida de la sonda HTTP no es JSON: "
            + redactar(sanitizar_texto(lineas[-1]))
        ) from error
    if not isinstance(resultados, list):
        raise ErrorMcp("la sonda HTTP no devolvió una lista")
    for resultado in resultados:
        if isinstance(resultado, dict):
            for campo in ("cuerpo", "error"):
                if isinstance(resultado.get(campo), str):
                    resultado[campo] = sanitizar_texto(resultado[campo])
    return resultados


def construir_sondas(destino: str) -> list[dict]:
    cabeceras_base = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
    }
    return [
        {
            "nombre": "sin_origin",
            "url": f"http://{destino}/mcp",
            "method": "POST",
            "headers": cabeceras_base,
            "con_token": True,
            "body": INICIALIZAR,
        },
        {
            "nombre": "origin_no_permitido",
            "url": f"http://{destino}/mcp",
            "method": "POST",
            "headers": cabeceras_base,
            "con_token": True,
            "origin": ORIGEN_NO_PERMITIDO,
            "body": INICIALIZAR,
        },
        {
            "nombre": "origin_permitido",
            "url": f"http://{destino}/mcp",
            "method": "POST",
            "headers": cabeceras_base,
            "con_token": True,
            "origin": ORIGEN_PERMITIDO,
            "body": INICIALIZAR,
        },
        {
            "nombre": "sin_token",
            "url": f"http://{destino}/mcp",
            "method": "POST",
            "headers": cabeceras_base,
            "con_token": False,
            "body": INICIALIZAR,
        },
    ]


def por_nombre(resultados: list[dict]) -> dict[str, dict]:
    return {
        str(resultado.get("nombre")): resultado
        for resultado in resultados
        if isinstance(resultado, dict)
    }


def resumir_http(resultado: dict | None) -> dict:
    if resultado is None:
        return {"http": None, "error": "sin resultado"}
    resumen = {
        "http": resultado.get("http"),
        "error_tipo": resultado.get("error_tipo"),
        "error": resultado.get("error"),
        "cuerpo": resultado.get("cuerpo"),
    }
    cabeceras = resultado.get("cabeceras")
    if isinstance(cabeceras, dict):
        if "access-control-allow-origin" in cabeceras:
            resumen["access_control_allow_origin"] = cabeceras[
                "access-control-allow-origin"
            ]
    return resumen


def servidor_de_respuesta(cuerpo: str | None) -> str | None:
    if not cuerpo:
        return None
    try:
        datos = json.loads(cuerpo)
    except json.JSONDecodeError:
        return None
    resultado = datos.get("result") if isinstance(datos, dict) else None
    if not isinstance(resultado, dict):
        return None
    info = resultado.get("serverInfo")
    if isinstance(info, dict):
        return info.get("name")
    return None


def probar_bind_por_defecto(
    red: str,
    obscura_dir: Path,
    nombre: str,
) -> dict:
    registro = {
        "comando": ["obscura", "mcp", "--http", "--allow-private-network"],
        "host_solicitado": None,
        "variables_entorno": {},
        "aceptado": False,
        "estado": None,
        "codigo_salida": None,
        "puertos_en_escucha_obscura": [],
        "logs": None,
        "alcance_desde_otro_contenedor": {
            "alcanzable": False,
            "http": None,
            "error": None,
        },
        "exito": False,
        "error": None,
    }
    try:
        crear_contenedor_mcp(nombre, red, obscura_dir)
        arranque = esperar_servidor(nombre)
        registro.update(
            {
                "aceptado": arranque["estado"] == "running",
                "estado": arranque["estado"],
                "codigo_salida": arranque["codigo_salida"],
                "puertos_en_escucha_obscura": arranque[
                    "puertos_en_escucha_obscura"
                ],
                "logs": arranque["logs"],
            }
        )
        sondas = [
            {
                "nombre": "conexion_sin_origin",
                "url": f"http://{nombre}:3000/mcp",
                "method": "POST",
                "headers": {
                    "Content-Type": "application/json",
                    "Accept": "application/json, text/event-stream",
                },
                "con_token": False,
                "body": INICIALIZAR,
            }
        ]
        resultados = sondear(red, nombre, sondas)
        resultado = resultados[0] if resultados else None
        alcanzable = bool(
            isinstance(resultado, dict) and resultado.get("http") is not None
        )
        error_sonda = (
            resultado.get("error") if isinstance(resultado, dict) else None
        )
        registro["alcance_desde_otro_contenedor"] = {
            "alcanzable": alcanzable,
            "http": resultado.get("http") if isinstance(resultado, dict) else None,
            "error_tipo": (
                resultado.get("error_tipo")
                if isinstance(resultado, dict)
                else None
            ),
            "error": error_sonda,
        }
        puertos = registro["puertos_en_escucha_obscura"]
        escucha_solo_loopback = bool(puertos) and all(
            puerto["direccion"].startswith("127.")
            or puerto["direccion"] == "::1"
            for puerto in puertos
        )
        escucha_127_3000 = any(
            puerto["direccion"] == "127.0.0.1" and puerto["puerto"] == 3000
            for puerto in puertos
        )
        rechazo_conexion = "connection refused" in str(error_sonda or "").lower()
        registro["exito"] = bool(
            registro["aceptado"]
            and escucha_solo_loopback
            and escucha_127_3000
            and not alcanzable
            and rechazo_conexion
        )
        if not registro["exito"]:
            registro["error"] = (
                "no se observó escucha exclusiva en loopback 127.0.0.1:3000 "
                "o la sonda no falló por conexión rechazada"
            )
    except Exception as error:
        registro["error"] = redactar(sanitizar_texto(str(error)))
    finally:
        detener_contenedor(nombre)
    return registro


def probar_rechazo_bind(
    red: str,
    obscura_dir: Path,
    nombre: str,
    *,
    token: str | None,
    token_bytes: int,
    descripcion: str,
    fragmento_esperado: str,
) -> dict:
    registro = {
        "descripcion": descripcion,
        "comando": [
            "obscura",
            "mcp",
            "--http",
            "--allow-private-network",
            "--host",
            "0.0.0.0",
        ],
        "host_solicitado": "0.0.0.0",
        "variables_entorno": {},
        "token_bytes": token_bytes,
        "aceptado": False,
        "estado": None,
        "codigo_salida": None,
        "logs": None,
        "fragmento_esperado": fragmento_esperado,
        "exito": False,
        "error": None,
    }
    if token is not None:
        registro["variables_entorno"]["OBSCURA_MCP_TOKEN"] = (
            f"<token sintético de {token_bytes} bytes>"
        )
    try:
        crear_contenedor_mcp(
            nombre,
            red,
            obscura_dir,
            host_alternativo=True,
            token=token,
        )
        rechazo = esperar_rechazo(nombre)
        registro.update(
            {
                "aceptado": rechazo["estado"] == "running",
                "estado": rechazo["estado"],
                "codigo_salida": rechazo["codigo_salida"],
                "logs": rechazo["logs"],
            }
        )
        texto = (registro["logs"] or "").lower()
        registro["exito"] = bool(
            not registro["aceptado"]
            and registro["codigo_salida"] not in (0, None)
            and fragmento_esperado.lower() in texto
        )
        if not registro["exito"]:
            registro["error"] = (
                "el servidor no rechazó el bind alternativo como se esperaba"
            )
    except Exception as error:
        registro["error"] = redactar(sanitizar_texto(str(error)))
    finally:
        detener_contenedor(nombre)
    return registro


def probar_bind_con_token(
    red: str,
    obscura_dir: Path,
    nombre: str,
) -> dict:
    registro = {
        "comando": [
            "obscura",
            "mcp",
            "--http",
            "--allow-private-network",
            "--host",
            "0.0.0.0",
        ],
        "host_solicitado": "0.0.0.0",
        "variables_entorno": {
            "OBSCURA_MCP_TOKEN": "<token sintético de 32 bytes>",
            "OBSCURA_MCP_ALLOWED_ORIGINS": ORIGEN_PERMITIDO,
        },
        "token_bytes": len(TOKEN_LARGO),
        "aceptado": False,
        "estado": None,
        "codigo_salida": None,
        "puertos_en_escucha_obscura": [],
        "logs": None,
        "sondas": {},
        "servidor": None,
        "origin_denegado": {
            "origin": ORIGEN_NO_PERMITIDO,
            "rechazado": False,
            "http": None,
        },
        "origin_permitido": {
            "origin": ORIGEN_PERMITIDO,
            "aceptado": False,
            "http": None,
        },
        "alcance_desde_otro_contenedor": {
            "alcanzable": False,
            "http": None,
        },
        "exito": False,
        "error": None,
    }
    try:
        crear_contenedor_mcp(
            nombre,
            red,
            obscura_dir,
            host_alternativo=True,
            token=TOKEN_LARGO,
            origenes_permitidos=ORIGEN_PERMITIDO,
        )
        arranque = esperar_servidor(nombre)
        registro.update(
            {
                "aceptado": arranque["estado"] == "running",
                "estado": arranque["estado"],
                "codigo_salida": arranque["codigo_salida"],
                "puertos_en_escucha_obscura": arranque[
                    "puertos_en_escucha_obscura"
                ],
                "logs": arranque["logs"],
            }
        )
        resultados = sondear(
            red,
            nombre,
            construir_sondas(f"{nombre}:3000"),
            token=TOKEN_LARGO,
        )
        mapa = por_nombre(resultados)
        registro["sondas"] = {
            clave: resumir_http(mapa.get(clave))
            for clave in (
                "sin_origin",
                "origin_no_permitido",
                "origin_permitido",
                "sin_token",
            )
        }
        sin_origin = mapa.get("sin_origin", {})
        origin_no = mapa.get("origin_no_permitido", {})
        origin_si = mapa.get("origin_permitido", {})
        sin_token = mapa.get("sin_token", {})
        registro["servidor"] = servidor_de_respuesta(
            sin_origin.get("cuerpo")
        )
        rechazado = bool(
            origin_no.get("http") == 403
            and "origin not allowed" in str(origin_no.get("cuerpo") or "")
        )
        registro["origin_denegado"] = {
            "origin": ORIGEN_NO_PERMITIDO,
            "rechazado": rechazado,
            "http": origin_no.get("http"),
        }
        aceptado_si = bool(
            origin_si.get("http") == 200
            and (
                origin_si.get("cabeceras", {}).get(
                    "access-control-allow-origin"
                )
                == ORIGEN_PERMITIDO
            )
        )
        registro["origin_permitido"] = {
            "origin": ORIGEN_PERMITIDO,
            "aceptado": aceptado_si,
            "http": origin_si.get("http"),
            "access_control_allow_origin": origin_si.get("cabeceras", {}).get(
                "access-control-allow-origin"
            ),
        }
        registro["sin_token_http"] = sin_token.get("http")
        alcanzable = bool(sin_origin.get("http") is not None)
        registro["alcance_desde_otro_contenedor"] = {
            "alcanzable": alcanzable,
            "http": sin_origin.get("http"),
        }
        puertos = registro["puertos_en_escucha_obscura"]
        escucha_abierta = any(
            puerto["direccion"] == "0.0.0.0" and puerto["puerto"] == 3000
            for puerto in puertos
        )
        registro["exito"] = bool(
            registro["aceptado"]
            and escucha_abierta
            and registro["alcance_desde_otro_contenedor"]["http"] == 200
            and registro["servidor"] == SERVIDOR_ESPERADO
            and rechazado
            and aceptado_si
            and sin_token.get("http") == 401
        )
        if not registro["exito"]:
            registro["error"] = (
                "alguna de las comprobaciones HTTP no coincidió con lo esperado"
            )
    except Exception as error:
        registro["error"] = redactar(sanitizar_texto(str(error)))
    finally:
        detener_contenedor(nombre)
    return registro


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
            "Mide bind, token y Origin del servidor MCP HTTP de Obscura "
            "en una red aislada."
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
    red = f"obscura-mcp-http-red-{sufijo}"
    nombres = [
        f"mcp-http-defecto-{sufijo}",
        f"mcp-http-sin-token-{sufijo}",
        f"mcp-http-token-corto-{sufijo}",
        f"mcp-http-con-token-{sufijo}",
    ]
    pruebas: dict[str, dict] = {}
    red_aislada: dict = {}
    try:
        for nombre in nombres:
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
        pruebas["bind_por_defecto"] = probar_bind_por_defecto(
            red, obscura_dir, nombres[0]
        )
        pruebas["bind_alternativo_sin_token"] = probar_rechazo_bind(
            red,
            obscura_dir,
            nombres[1],
            token=None,
            token_bytes=0,
            descripcion="bind a 0.0.0.0 sin token",
            fragmento_esperado="without authentication",
        )
        pruebas["token_corto_rechazado"] = probar_rechazo_bind(
            red,
            obscura_dir,
            nombres[2],
            token=TOKEN_CORTO,
            token_bytes=len(TOKEN_CORTO),
            descripcion="bind a 0.0.0.0 con token de 31 bytes",
            fragmento_esperado="at least 32 bytes",
        )
        pruebas["bind_alternativo_con_token"] = probar_bind_con_token(
            red, obscura_dir, nombres[3]
        )
        for clave, prueba in pruebas.items():
            print(
                f"{clave}: aceptado={prueba.get('aceptado')} "
                f"exito={prueba['exito']} error={prueba.get('error')}"
            )
    finally:
        for nombre in nombres:
            detener_contenedor(nombre)
        try:
            ejecutar_docker(["network", "rm", red], timeout=20)
        except Exception:
            pass

    red_ok = bool(
        red_aislada.get("internal") is True
        and red_aislada.get("gateway_mode_ipv4") == "isolated"
    )
    exito = bool(
        red_ok
        and all(prueba["exito"] for prueba in pruebas.values())
    )
    con_token = pruebas.get("bind_alternativo_con_token", {})
    registro_final = {
        "experimento": EXPERIMENTO,
        "fase": FASE,
        "bloque": BLOQUE,
        "estado_resultado": ESTADO,
        "motivo_estado": MOTIVO_ESTADO,
        "fecha_utc": ahora_utc(),
        "objetivo": (
            "Comprobar en red aislada el bind por defecto del MCP HTTP, el "
            "rechazo de bind alternativo sin token o con token corto, la "
            "aceptación con token de 32 bytes, el rechazo de Origin no "
            "permitido y el alcance desde otro contenedor."
        ),
        "cliente": {
            "script": "scripts/obscura/medir_mcp_http.py",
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
            "transporte": "http",
            "imagen_sonda": IMAGEN_PAGINAS,
            "contencion": (
                "red interna aislada con gateway_mode_ipv4=isolated, sin "
                "salida a Internet ni al host; contenedores read-only, "
                "cap-drop ALL, no-new-privileges, uid/gid 65532 y tmpfs; "
                "servidor MCP y sonda en contenedores separados"
            ),
        },
        "red": {
            "nombre": "red interna aislada con gateway aislado",
            **red_aislada,
        },
        "pruebas": pruebas,
        "resumen": {
            "bind_por_defecto": (
                "127.0.0.1:3000"
                if pruebas.get("bind_por_defecto", {}).get("exito")
                else None
            ),
            "bind_alternativo_sin_token_rechazado": bool(
                pruebas.get("bind_alternativo_sin_token", {}).get("exito")
            ),
            "token_31_bytes_rechazado": bool(
                pruebas.get("token_corto_rechazado", {}).get("exito")
            ),
            "token_32_bytes_aceptado": bool(con_token.get("aceptado")),
            "origin_no_permitido_rechazado": bool(
                con_token.get("origin_denegado", {}).get("rechazado")
            ),
            "bind_por_defecto_no_alcanzable_desde_otro_contenedor": bool(
                pruebas.get("bind_por_defecto", {}).get("exito")
                and pruebas.get("bind_por_defecto", {})
                .get("alcance_desde_otro_contenedor", {})
                .get("alcanzable")
                is False
            ),
            "alcance_desde_otro_contenedor_con_token": bool(
                con_token.get("alcance_desde_otro_contenedor", {}).get(
                    "alcanzable"
                )
            ),
            "exito": exito,
        },
        "exito": exito,
    }
    escribir_json(Path(args.salida), registro_final)
    print(
        f"escrito: {args.salida} (exito={exito}, "
        f"red_ok={red_ok}, pruebas={len(pruebas)})"
    )
    return 0 if exito else 1


if __name__ == "__main__":
    sys.exit(main())

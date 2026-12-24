#!/usr/bin/env python3
"""Cliente MCP mínimo de Obscura y agente directo sin modelo (fase 2b).

Fija el cliente por stdio que habla con el servidor MCP de Obscura v0.2.9 en
un contenedor endurecido, valida el subconjunto de herramientas del juego y
ejecuta tareas fijas de lectura y de formulario simple sin modelo local.

Cada ejecución abre un proceso MCP nuevo en la red interna aislada con el
servidor de páginas del set de prueba, registra los turnos y su resultado, y
escribe una línea JSON en `datos/agente.jsonl`. La tarea de lectura usa
navegación y extracción Markdown; la de formulario usa instantánea, relleno y
clic. El presupuesto es de ocho turnos por tarea. Tres fallos seguidos paran
la secuencia y se anotan en la última línea registrada.

Uso desde la raíz del clon:
    OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \\
        python3 scripts/obscura/agente_mcp.py

Variables y opciones:
    OBSCURA_DIR        directorio con los binarios verificados de Obscura v0.2.9
    --repeticiones N   ejecuciones por tarea (por defecto 5)
    --salida RUTA      JSONL de salida (por defecto el `datos/agente.jsonl` del experimento)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import select
import shutil
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
SALIDA_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/agente.jsonl"
)
PAGINAS_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/set-prueba/paginas"
)

IMAGEN_DISTROLESS = (
    "gcr.io/distroless/cc-debian12:nonroot@sha256:"
    "9dac0a79194e45a7da0158a9c6da57b217585af0786db3845d1f0ec1a0dd182f"
)
IMAGEN_PAGINAS = (
    "python:3.12-alpine@sha256:"
    "c5ba3deef00c7758561a0f03c26f44f10589263d40e732b8748e0d1f38f6dd89"
)
OBSCURA_RELEASE = "v0.2.9"
OBSCURA_BINARIO_SHA256 = "9ff59224959a0a0940cadf7de9a132f8dd23e89bb389b835190e21195f5c259f"
OBSCURA_WORKER_SHA256 = "2740deaab64310247ff18bc99ba687eb118d4c0dec405eb47d099f33968680bc"
BLOQUE = "2026-12-24-1"
EXPERIMENTO = "2026-12-21-navegador-agente-obscura"
FASE = "2b"
ESTADO = "Parcial"
MOTIVO_ESTADO = (
    "Medición de un solo bloque (2026-12-24-1) y cliente directo sin modelo: "
    "valida el MCP y las tareas fijas; no mide el comportamiento de un modelo "
    "local."
)

PRESUPUESTO_TURNOS = 8
MAX_CHARS = 4000
TIMEOUT_MCP = 30
TIMEOUT_COMANDO = 30
HERRAMIENTAS_JUEGO = [
    "browser_navigate",
    "browser_snapshot",
    "browser_markdown",
    "browser_fill_form",
    "browser_click",
]

URL_LECTURA = "http://paginas:8080/estatica.html"
URL_FORMULARIO = "http://paginas:8080/formulario.html"

ENUNCIADO_LECTURA = (
    "Lee la página estática del set de pruebas y responde tres preguntas: "
    "1) ¿Cuál es el título principal? "
    "2) ¿Qué tres ideas anota el laboratorio? "
    "3) ¿Qué dos figuras locales describe la página?"
)

PREGUNTAS_LECTURA = [
    {
        "id": "titulo_principal",
        "pregunta": "¿Cuál es el título principal (H1)?",
        "respuesta": "Cuaderno de campo: lectura estática",
        "evidencias": ["Cuaderno de campo: lectura estática"],
    },
    {
        "id": "tres_ideas",
        "pregunta": "¿Qué tres ideas anota el laboratorio?",
        "respuesta": (
            "medir antes de afirmar; aislar la red de salida; "
            "separar lo observado de lo esperado"
        ),
        "evidencias": [
            "medir antes de afirmar",
            "aislar la red de salida",
            "separar lo observado de lo esperado",
        ],
    },
    {
        "id": "dos_figuras",
        "pregunta": "¿Qué dos figuras locales describe la página?",
        "respuesta": (
            "Logotipo SVG local; Imagen PNG local de 48 × 48 píxeles"
        ),
        "evidencias": [
            "Logotipo SVG local",
            "Imagen PNG local de 48 × 48 píxeles",
        ],
    },
]

ENUNCIADO_FORMULARIO = (
    "Rellena el formulario de contacto sintético con nombre «Ana Prueba», "
    "correo «ana@example.test» y mensaje «Mensaje sintético de prueba», "
    "envía el formulario y comprueba el resultado."
)

CAMPOS_FORMULARIO = [
    ("nombre", "Nombre", "Ana Prueba"),
    ("correo", "Correo", "ana@example.test"),
    ("mensaje", "Mensaje", "Mensaje sintético de prueba"),
]
RESULTADO_FORMULARIO_ESPERADO = (
    "Formulario válido: Ana Prueba <ana@example.test>."
)

PATRONES_REF = {
    "nombre": re.compile(r'ref=(\S+) input "Nombre"', re.MULTILINE),
    "correo": re.compile(r'ref=(\S+) input "Correo"', re.MULTILINE),
    "mensaje": re.compile(r'ref=(\S+) textarea "Mensaje"', re.MULTILINE),
    "enviar": re.compile(r'ref=(\S+) button "Enviar"', re.MULTILINE),
}


class ErrorDeEjecucion(RuntimeError):
    """Fallo registrable de una ejecución del agente."""


class ErrorMcp(RuntimeError):
    """Fallo del cliente MCP o del servidor."""


def ahora_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_archivo(ruta: Path) -> str:
    digest = hashlib.sha256()
    with ruta.open("rb") as fichero:
        for bloque in iter(lambda: fichero.read(1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def redactar(texto: object) -> str:
    cadena = str(texto)
    reemplazos = [
        str(Path.home()),
        str(RAIZ),
        "/home/",
        "/tmp/",
    ]
    for prefijo in reemplazos:
        cadena = cadena.replace(prefijo, "<ruta-local>/")
    return cadena[:500]


def ejecutar_docker(
    args: list[str], timeout: int = TIMEOUT_COMANDO
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            ["docker", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise ErrorMcp(f"docker {args[0]}: {redactar(error)}") from error


def comprobar_docker(args: list[str], timeout: int = TIMEOUT_COMANDO) -> None:
    proceso = ejecutar_docker(args, timeout=timeout)
    if proceso.returncode != 0:
        detalle = (proceso.stderr or proceso.stdout).strip()
        raise ErrorMcp(
            f"docker {args[0]} falló: {redactar(detalle)}"
        )


def verificar_binarios(obscura_dir: Path) -> dict[str, str]:
    hashes: dict[str, str] = {}
    for binario, esperado in (
        ("obscura", OBSCURA_BINARIO_SHA256),
        ("obscura-worker", OBSCURA_WORKER_SHA256),
    ):
        ruta = obscura_dir / binario
        if not ruta.is_file():
            raise ErrorMcp(f"no existe {binario} en el directorio de Obscura")
        digest = sha256_archivo(ruta)
        if digest != esperado:
            raise ErrorMcp(
                f"SHA256 de {binario} no coincide con el fijado para "
                f"{OBSCURA_RELEASE}: {digest}"
            )
        hashes[binario] = digest
    return hashes


def arrancar_paginas(paginas_dir: Path, red: str, nombre: str) -> None:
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
            "--mount",
            f"type=bind,src={paginas_dir},dst=/srv/paginas,readonly",
            IMAGEN_PAGINAS,
            "python3",
            "-m",
            "http.server",
            "8080",
            "--bind",
            "0.0.0.0",
            "--directory",
            "/srv/paginas",
        ],
        timeout=60,
    )
    limite = time.monotonic() + 10
    while time.monotonic() < limite:
        prueba = ejecutar_docker(
            [
                "exec",
                nombre,
                "python3",
                "-c",
                (
                    "import urllib.request; "
                    "urllib.request.urlopen('http://127.0.0.1:8080/estatica.html', "
                    "timeout=2).read(16)"
                ),
            ],
            timeout=5,
        )
        if prueba.returncode == 0:
            return
        time.sleep(0.2)
    raise ErrorMcp("el servidor de páginas no respondió en 10 s")


def detener_contenedor(nombre: str) -> None:
    try:
        subprocess.run(
            ["docker", "rm", "-f", nombre],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        pass


class ClienteMcp:
    """Cliente MCP mínimo por stdio para un proceso Obscura en contenedor."""

    def __init__(self, obscura_dir: Path, red: str, nombre: str) -> None:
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
            "mcp",
            "--allow-private-network",
        ]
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

    def _siguiente(self) -> int:
        self.siguiente_id += 1
        return self.siguiente_id

    def _enviar(self, mensaje: dict) -> None:
        if self.proceso.stdin is None:
            raise ErrorMcp("stdin MCP no disponible")
        try:
            self.proceso.stdin.write(
                (json.dumps(mensaje, ensure_ascii=False) + "\n").encode("utf-8")
            )
            self.proceso.stdin.flush()
        except OSError as error:
            raise ErrorMcp(f"escritura MCP: {redactar(error)}") from error

    def _leer_linea(self, timeout: float) -> bytes:
        if self.proceso.stdout is None:
            raise ErrorMcp("stdout MCP no disponible")
        fd = self.proceso.stdout.fileno()
        limite = time.monotonic() + timeout
        while b"\n" not in self.buffer:
            restante = limite - time.monotonic()
            if restante <= 0:
                raise ErrorMcp(f"tiempo agotado esperando respuesta MCP ({timeout:g} s)")
            listos, _, _ = select.select([fd], [], [], min(restante, 0.5))
            if not listos:
                if self.proceso.poll() is not None:
                    raise ErrorMcp(
                        "el proceso MCP terminó antes de responder: "
                        + self._stderr()
                    )
                continue
            trozo = os.read(fd, 65536)
            if not trozo:
                raise ErrorMcp(
                    "salida MCP cerrada antes de responder: " + self._stderr()
                )
            self.buffer += trozo
        linea, self.buffer = self.buffer.split(b"\n", 1)
        return linea

    def _stderr(self) -> str:
        try:
            self.errores.seek(0)
            texto = self.errores.read().decode("utf-8", errors="replace").strip()
        except OSError:
            return "stderr no disponible"
        return redactar(texto) if texto else "sin stderr"

    def _recibir(self, id_esperado: int, timeout: float = TIMEOUT_MCP) -> dict:
        limite = time.monotonic() + timeout
        while True:
            restante = limite - time.monotonic()
            if restante <= 0:
                raise ErrorMcp(
                    f"tiempo agotado esperando respuesta MCP id={id_esperado}"
                )
            linea = self._leer_linea(restante).decode("utf-8", errors="replace")
            texto = linea.strip()
            if not texto:
                continue
            try:
                mensaje = json.loads(texto)
            except json.JSONDecodeError:
                continue
            if isinstance(mensaje, dict) and mensaje.get("id") == id_esperado:
                if "error" in mensaje:
                    raise ErrorMcp(
                        f"error JSON-RPC: {redactar(mensaje['error'])}"
                    )
                return mensaje

    def peticion(self, metodo: str, params: dict) -> dict:
        id_peticion = self._siguiente()
        self._enviar(
            {
                "jsonrpc": "2.0",
                "id": id_peticion,
                "method": metodo,
                "params": params,
            }
        )
        return self._recibir(id_peticion)

    def _inicializar(self) -> dict:
        respuesta = self.peticion(
            "initialize",
            {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "agente-mcp-minimo", "version": "1"},
            },
        )
        resultado = respuesta.get("result")
        if not isinstance(resultado, dict):
            raise ErrorMcp("initialize no devolvió un objeto result")
        info = resultado.get("serverInfo") if isinstance(resultado.get("serverInfo"), dict) else {}
        if info.get("name") != "obscura-mcp":
            raise ErrorMcp(
                f"servidor MCP inesperado: {info.get('name')!r}"
            )
        self._enviar({"jsonrpc": "2.0", "method": "notifications/initialized"})
        catalogo = self.peticion("tools/list", {})
        herramientas = catalogo.get("result", {}).get("tools")
        if not isinstance(herramientas, list):
            raise ErrorMcp("tools/list no devolvió una lista de herramientas")
        nombres = {
            herramienta.get("name")
            for herramienta in herramientas
            if isinstance(herramienta, dict)
        }
        faltan = [nombre for nombre in HERRAMIENTAS_JUEGO if nombre not in nombres]
        if faltan:
            raise ErrorMcp(f"faltan herramientas del juego: {', '.join(faltan)}")
        return {
            "protocolVersion": resultado.get("protocolVersion"),
            "serverInfo": {
                "name": info.get("name"),
                "version": info.get("version"),
            },
            "herramientas_disponibles": len(herramientas),
            "herramientas_juego_presentes": True,
        }

    def llamar_herramienta(self, nombre: str, argumentos: dict) -> dict:
        respuesta = self.peticion(
            "tools/call", {"name": nombre, "arguments": argumentos}
        )
        resultado = respuesta.get("result")
        if not isinstance(resultado, dict):
            raise ErrorMcp(f"{nombre} no devolvió un objeto result")
        textos: list[str] = []
        contenido = resultado.get("content")
        if isinstance(contenido, list):
            for elemento in contenido:
                if isinstance(elemento, dict) and elemento.get("type") == "text":
                    textos.append(str(elemento.get("text", "")))
        error = bool(resultado.get("isError"))
        texto = "\n".join(textos)
        if error:
            raise ErrorMcp(f"{nombre} devolvió error: {redactar(texto)}")
        return {"texto": texto, "es_error": error, "resultado_crudo": resultado}

    def cerrar(self) -> None:
        proceso = getattr(self, "proceso", None)
        if proceso is not None:
            try:
                if proceso.stdin is not None:
                    proceso.stdin.close()
            except OSError:
                pass
            try:
                proceso.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proceso.kill()
                try:
                    proceso.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    pass
        detener_contenedor(self.nombre)
        if hasattr(self, "errores"):
            try:
                self.errores.close()
            except OSError:
                pass


def registrar_turno(
    cliente: ClienteMcp,
    turnos: list[dict],
    herramienta: str,
    argumentos: dict,
) -> str:
    numero = len(turnos) + 1
    if numero > PRESUPUESTO_TURNOS:
        raise ErrorDeEjecucion(
            f"presupuesto de {PRESUPUESTO_TURNOS} turnos agotado"
        )
    if herramienta not in HERRAMIENTAS_JUEGO:
        raise ErrorDeEjecucion(
            f"herramienta fuera del juego: {herramienta}"
        )
    inicio = time.perf_counter()
    registro = {
        "turno": numero,
        "herramienta": herramienta,
        "argumentos": argumentos,
        "ok": False,
        "duracion_ms": None,
        "resultado": None,
    }
    try:
        respuesta = cliente.llamar_herramienta(herramienta, argumentos)
    except Exception as error:
        registro["duracion_ms"] = round(
            (time.perf_counter() - inicio) * 1000, 3
        )
        registro["error"] = redactar(error)
        turnos.append(registro)
        raise ErrorDeEjecucion(
            f"turno {numero} ({herramienta}) falló: {redactar(error)}"
        ) from error
    registro["duracion_ms"] = round((time.perf_counter() - inicio) * 1000, 3)
    registro["ok"] = True
    registro["resultado"] = respuesta["texto"]
    turnos.append(registro)
    return respuesta["texto"]


def evaluar_lectura(texto: str) -> list[dict]:
    respuestas: list[dict] = []
    for pregunta in PREGUNTAS_LECTURA:
        faltan = [
            evidencia
            for evidencia in pregunta["evidencias"]
            if evidencia not in texto
        ]
        respuestas.append(
            {
                "id": pregunta["id"],
                "pregunta": pregunta["pregunta"],
                "respuesta": None if faltan else pregunta["respuesta"],
                "encontrada": not faltan,
                "evidencias_faltantes": faltan,
            }
        )
    return respuestas


def ejecutar_lectura(cliente: ClienteMcp, turnos: list[dict]) -> dict:
    registrar_turno(
        cliente,
        turnos,
        "browser_navigate",
        {"url": URL_LECTURA, "waitUntil": "load"},
    )
    texto = registrar_turno(
        cliente,
        turnos,
        "browser_markdown",
        {"max_chars": MAX_CHARS},
    )
    respuestas = evaluar_lectura(texto)
    exito = all(respuesta["encontrada"] for respuesta in respuestas)
    return {
        "turnos": turnos,
        "turnos_usados": len(turnos),
        "exito": exito,
        "resultado": "completada" if exito else "fallida",
        "respuesta_final": {"respuestas": respuestas},
        "error": None
        if exito
        else "la extracción no contiene todas las respuestas esperadas",
    }


def extraer_refs(texto_snapshot: str) -> dict[str, str]:
    refs: dict[str, str] = {}
    for nombre, patron in PATRONES_REF.items():
        coincidencia = patron.search(texto_snapshot)
        if not coincidencia:
            raise ErrorDeEjecucion(
                f"no se encontró la referencia de {nombre} en la instantánea"
            )
        refs[nombre] = coincidencia.group(1)
    return refs


def ejecutar_formulario(cliente: ClienteMcp, turnos: list[dict]) -> dict:
    registrar_turno(
        cliente,
        turnos,
        "browser_navigate",
        {"url": URL_FORMULARIO, "waitUntil": "load"},
    )
    instantanea = registrar_turno(
        cliente,
        turnos,
        "browser_snapshot",
        {"max_chars": MAX_CHARS},
    )
    refs = extraer_refs(instantanea)
    campos = [
        {"ref": refs[nombre], "value": valor}
        for nombre, _etiqueta, valor in CAMPOS_FORMULARIO
    ]
    registrar_turno(
        cliente,
        turnos,
        "browser_fill_form",
        {"fields": campos},
    )
    registrar_turno(
        cliente,
        turnos,
        "browser_click",
        {"ref": refs["enviar"]},
    )
    instantanea_final = registrar_turno(
        cliente,
        turnos,
        "browser_snapshot",
        {"max_chars": MAX_CHARS},
    )
    resultado_presente = RESULTADO_FORMULARIO_ESPERADO in instantanea_final
    sin_errores = "Revisa los campos marcados." not in instantanea_final
    exito = resultado_presente and sin_errores
    return {
        "turnos": turnos,
        "turnos_usados": len(turnos),
        "exito": exito,
        "resultado": "completada" if exito else "fallida",
        "respuesta_final": {
            "resultado_esperado": RESULTADO_FORMULARIO_ESPERADO,
            "resultado_presente": resultado_presente,
            "sin_errores_validacion": sin_errores,
        },
        "error": None
        if exito
        else "el resultado esperado del formulario no apareció",
    }


def ejecutar_tarea(
    tarea: str,
    indice: int,
    obscura_dir: Path,
    red: str,
    sufijo: str,
    hashes_obscura: dict[str, str],
    hash_cliente: str,
) -> dict:
    inicio = time.perf_counter()
    inicio_utc = ahora_utc()
    nombre_mcp = f"obscura-agente-mcp-{sufijo}-{tarea[:3]}-{indice}"
    cliente = None
    turnos: list[dict] = []
    registro = {
        "experimento": EXPERIMENTO,
        "fase": FASE,
        "bloque": BLOQUE,
        "estado_resultado": ESTADO,
        "motivo_estado": MOTIVO_ESTADO,
        "fecha_utc": inicio_utc,
        "tarea": tarea,
        "ejecucion": indice,
        "modo": "directo_sin_modelo",
        "modelo": None,
        "enunciado": ENUNCIADO_LECTURA
        if tarea == "lectura"
        else ENUNCIADO_FORMULARIO,
        "presupuesto_turnos": PRESUPUESTO_TURNOS,
        "herramientas_juego": HERRAMIENTAS_JUEGO,
        "cliente": {
            "script": "scripts/obscura/agente_mcp.py",
            "sha256": hash_cliente,
        },
        "obscura": {
            "release": OBSCURA_RELEASE,
            "binario_sha256": hashes_obscura["obscura"],
            "worker_sha256": hashes_obscura["obscura-worker"],
            "imagen": IMAGEN_DISTROLESS,
            "transporte": "stdio",
            "contencion": (
                "red interna aislada, sin salida a Internet ni al host; "
                "contenedor read-only, cap-drop ALL, no-new-privileges, "
                "uid/gid 65532, pids_limit 256, memory 512m y tmpfs para "
                "/tmp y /var/lib/obscura; páginas servidas por contenedor "
                "read-only con alias paginas:8080"
            ),
        },
        "servidor_mcp": None,
        "turnos": [],
        "turnos_usados": 0,
        "exito": False,
        "resultado": "fallida",
        "respuesta_final": None,
        "error": None,
        "duracion_ms": None,
        "fallos_seguidos": 0,
        "detencion_por_tres_fallos": False,
    }
    try:
        cliente = ClienteMcp(obscura_dir, red, nombre_mcp)
        registro["servidor_mcp"] = cliente.inicializacion
        resultado = (
            ejecutar_lectura(cliente, turnos)
            if tarea == "lectura"
            else ejecutar_formulario(cliente, turnos)
        )
        for campo in (
            "exito",
            "resultado",
            "respuesta_final",
            "error",
        ):
            registro[campo] = resultado[campo]
    except Exception as error:
        registro["exito"] = False
        registro["resultado"] = "fallida"
        registro["error"] = redactar(error)
    finally:
        registro["turnos"] = turnos
        registro["turnos_usados"] = len(turnos)
        if cliente is not None:
            cliente.cerrar()
        registro["duracion_ms"] = round(
            (time.perf_counter() - inicio) * 1000, 3
        )
    return registro


def escribir_jsonl(ruta: Path, registros: list[dict]) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    contenido = "".join(
        json.dumps(registro, ensure_ascii=False) + "\n"
        for registro in registros
    )
    with tempfile.NamedTemporaryFile(
        mode="w",
        encoding="utf-8",
        dir=ruta.parent,
        prefix=f".{ruta.name}.",
        delete=False,
    ) as temporal:
        temporal.write(contenido)
        nombre_temporal = Path(temporal.name)
    os.replace(nombre_temporal, ruta)


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Cliente MCP mínimo y agente directo sin modelo para las tareas "
            "de lectura y formulario de Obscura."
        )
    )
    parser.add_argument(
        "--obscura-dir",
        default=os.environ.get("OBSCURA_DIR"),
        help="directorio con obscura y obscura-worker (o variable OBSCURA_DIR)",
    )
    parser.add_argument(
        "--repeticiones",
        type=int,
        default=5,
        help="ejecuciones por tarea (por defecto 5)",
    )
    parser.add_argument(
        "--salida",
        default=str(SALIDA_POR_DEFECTO),
        help="archivo JSONL de salida",
    )
    parser.add_argument(
        "--paginas-dir",
        default=str(PAGINAS_POR_DEFECTO),
        help="directorio del set de páginas propio",
    )
    args = parser.parse_args()

    if not args.obscura_dir:
        parser.error("falta --obscura-dir o OBSCURA_DIR")
    if args.repeticiones < 1:
        parser.error("--repeticiones debe ser al menos 1")
    if shutil.which("docker") is None:
        parser.error("falta docker en el PATH")
    obscura_dir = Path(args.obscura_dir).resolve()
    paginas_dir = Path(args.paginas_dir).resolve()
    if not paginas_dir.is_dir():
        parser.error("no existe el directorio de páginas")
    hashes_obscura = verificar_binarios(obscura_dir)
    hash_cliente = sha256_archivo(Path(__file__).resolve())

    sufijo = uuid.uuid4().hex[:8]
    red = f"obscura-agente-red-{sufijo}"
    nombre_paginas = f"obscura-agente-paginas-{sufijo}"
    registros: list[dict] = []
    fallos_seguidos = 0
    detenido = False
    try:
        comprobar_docker(["network", "create", "--internal", red])
        arrancar_paginas(paginas_dir, red, nombre_paginas)
        for tarea in ("lectura", "formulario"):
            for indice in range(1, args.repeticiones + 1):
                registro = ejecutar_tarea(
                    tarea,
                    indice,
                    obscura_dir,
                    red,
                    sufijo,
                    hashes_obscura,
                    hash_cliente,
                )
                if registro["exito"]:
                    fallos_seguidos = 0
                else:
                    fallos_seguidos += 1
                registro["fallos_seguidos"] = fallos_seguidos
                if fallos_seguidos >= 3:
                    registro["detencion_por_tres_fallos"] = True
                    detenido = True
                registros.append(registro)
                print(
                    f"{tarea} {indice}/{args.repeticiones}: "
                    f"{registro['resultado']} "
                    f"(turnos={registro['turnos_usados']}, "
                    f"fallos_seguidos={fallos_seguidos})"
                )
                if detenido:
                    print(
                        "Detenido: tres ejecuciones fallidas seguidas; "
                        f"se anota en {args.salida}"
                    )
                    break
            if detenido:
                break
    finally:
        detener_contenedor(nombre_paginas)
        try:
            subprocess.run(
                ["docker", "network", "rm", red],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass

    escribir_jsonl(Path(args.salida), registros)
    completadas = sum(1 for registro in registros if registro["exito"])
    print(
        f"escrito: {args.salida} "
        f"({len(registros)} ejecuciones, {completadas} completadas)"
    )
    return 1 if detenido else 0


if __name__ == "__main__":
    sys.exit(main())

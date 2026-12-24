#!/usr/bin/env python3
"""Fase 2a del experimento 2026-12-21-navegador-agente-obscura.

Cuenta las herramientas que expone el servidor MCP de Obscura por stdio con el
catálogo completo y con --slim, y mide en tokens el esquema de cada catálogo con
el tokenizador del modelo fijado (qwen2.5-coder:7b). Escribe el resultado en
docs/experimentos/2026-12-21-navegador-agente-obscura/datos/mcp-esquema.json.

Uso desde la raíz del clon:
  OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \
  LAB_MODELO=<ruta-al-gguf-fijado> \
  LLAMA_SERVER=<ruta-al-binario-llama-server> \
    python3 scripts/obscura/medir_esquema_mcp.py

O si ya hay un llama-server local con ese modelo:
  OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \
    python3 scripts/obscura/medir_esquema_mcp.py \
    --tokenizador-url http://127.0.0.1:18082

Qué hace:
- Ejecuta el binario fijado de Obscura v0.2.9 en un contenedor distroless con
  red desactivada, raíz de solo lectura, usuario 65532, cap_drop ALL,
  no-new-privileges, pids_limit, mem_limit y tmpfs para /tmp y /var/lib/obscura.
- Habla MCP por stdio: initialize, espera su respuesta, notifications/initialized
  y tools/list.
- Repite la captura del catálogo para comprobar que es determinista.
- Cuenta tokens con POST /tokenize del tokenizador del modelo fijado, sobre el
  JSON compacto reconstruido como {"tools": [...]} a partir de la lista `tools`
  de `tools/list` (conserva esa lista y descarta otras claves de `result` si las
  hubiera); también anota el JSON indentado y la línea JSON-RPC completa para
  que la cifra sea trazable.
- Compara el esquema con la ventana de contexto de 16K del laboratorio.

Si se arranca el tokenizador, el script usa el binario y el archivo indicados,
verifica el SHA256 fijado del GGUF y del binario llama-server, lo ejecuta en un
contenedor contenido conectado solo a una red interna de Docker, y retira el
contenedor y la red al terminar. No escribe rutas locales en el artefacto.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import select
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime, timezone
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[2]
SALIDA_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/mcp-esquema.json"
)

IMAGEN_DISTROLESS = (
    "gcr.io/distroless/cc-debian12:nonroot@sha256:"
    "9dac0a79194e45a7da0158a9c6da57b217585af0786db3845d1f0ec1a0dd182f"
)
OBSCURA_RELEASE = "v0.2.9"
OBSCURA_BINARIO_SHA256 = "9ff59224959a0a0940cadf7de9a132f8dd23e89bb389b835190e21195f5c259f"
OBSCURA_WORKER_SHA256 = "2740deaab64310247ff18bc99ba687eb118d4c0dec405eb47d099f33968680bc"
MODELO_ID = "qwen2.5-coder:7b"
MODELO_ARCHIVO = "qwen2.5-coder-7b-instruct-q4_k_m.gguf"
MODELO_SHA256 = "1664fccab734674a50763490a8c6931b70e3f2f8ec10031b54806d30e5f956b6"
LLAMA_SERVER_SHA256 = "3c7090fb24b8461565e7c93b2e9731b09b876ded1003555bdc6467366c3d3f42"
VENTANA_CONTEXTO = 16384
BLOQUE = "2026-12-23-1"
NOTA_LIMITE_BLOQUE = (
    "Un solo bloque de mediciones (bloque 2026-12-23-1): según el protocolo, "
    "el resultado queda en estado Parcial, no Validado. No hay un segundo "
    "bloque independiente que permita declarar reproducibilidad."
)

TIMEOUT_ARRANQUE_TOKENIZADOR = 120
TIMEOUT_MCP = 30


def ahora_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256_archivo(ruta: Path) -> str:
    digest = hashlib.sha256()
    with ruta.open("rb") as fichero:
        for bloque in iter(lambda: fichero.read(1024 * 1024), b""):
            digest.update(bloque)
    return digest.hexdigest()


def docker(args: list[str], check: bool = True, timeout: int = 30) -> subprocess.CompletedProcess:
    proceso = subprocess.run(
        ["docker", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )
    if check and proceso.returncode != 0:
        detalle = (proceso.stderr or proceso.stdout).strip()[:500]
        raise RuntimeError(f"docker {args[0]} falló: {detalle}")
    return proceso


def version_llama_server(binario: Path) -> str:
    bin_dir = binario.parent
    proceso = docker(
        [
            "run",
            "--rm",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--security-opt",
            "no-new-privileges:true",
            "--pids-limit",
            "32",
            "--memory",
            "256m",
            "--user",
            f"{os.getuid()}:{os.getgid()}",
            "--tmpfs",
            "/tmp:rw,nosuid,nodev,noexec,size=16m",
            "--mount",
            f"type=bind,src={bin_dir},dst=/opt/bin,readonly",
            "--entrypoint",
            "/opt/bin/llama-server",
            IMAGEN_DISTROLESS,
            "--version",
        ],
        check=False,
        timeout=30,
    )
    salida = (proceso.stdout + "\n" + proceso.stderr).strip().splitlines()
    for linea in salida:
        if "version:" in linea:
            return linea.strip()
    return salida[0].strip() if salida else "sin salida"


def detener_tokenizador(contenedor: dict | None) -> None:
    if not contenedor:
        return
    nombre = contenedor.get("nombre")
    red = contenedor.get("red")
    if nombre:
        subprocess.run(
            ["docker", "rm", "-f", nombre],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    if red:
        subprocess.run(
            ["docker", "network", "rm", red],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )


def arrancar_tokenizador(binario: Path, modelo: Path) -> dict:
    sufijo = uuid.uuid4().hex[:8]
    contenedor = {
        "nombre": f"obscura-tokenizador-{sufijo}",
        "red": f"obscura-red-{sufijo}",
    }
    nombre = contenedor["nombre"]
    red = contenedor["red"]
    bin_dir = binario.parent
    try:
        docker(["network", "create", "--internal", red])
        docker(
            [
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
                "128",
                "--memory",
                "8g",
                "--user",
                f"{os.getuid()}:{os.getgid()}",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,noexec,size=64m",
                "--mount",
                f"type=bind,src={bin_dir},dst=/opt/bin,readonly",
                "--mount",
                f"type=bind,src={modelo},dst=/models/model.gguf,readonly",
                "--entrypoint",
                "/opt/bin/llama-server",
                IMAGEN_DISTROLESS,
                "-m",
                "/models/model.gguf",
                "--host",
                "0.0.0.0",
                "--port",
                "8080",
                "-c",
                "2048",
                "-t",
                "4",
                "--no-warmup",
            ]
        )
        ip = docker(
            [
                "inspect",
                "-f",
                "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",
                nombre,
            ],
            timeout=15,
        ).stdout.strip()
        if not ip:
            raise RuntimeError("no se obtuvo la dirección interna del tokenizador")
        url = f"http://{ip}:8080"
        limite = time.monotonic() + TIMEOUT_ARRANQUE_TOKENIZADOR
        while time.monotonic() < limite:
            estado = docker(
                ["inspect", "-f", "{{.State.Running}}", nombre],
                check=False,
                timeout=10,
            ).stdout.strip()
            if estado != "true":
                break
            try:
                with urllib.request.urlopen(url + "/health", timeout=2) as respuesta:
                    if respuesta.status == 200:
                        contenedor["url"] = url
                        return contenedor
            except (urllib.error.URLError, TimeoutError, OSError):
                time.sleep(0.5)
        logs = docker(["logs", "--tail", "20", nombre], check=False, timeout=10)
        detalle = (logs.stdout + "\n" + logs.stderr).strip()[:1000]
        detener_tokenizador(contenedor)
        raise RuntimeError(
            "llama-server no respondió a /health a tiempo"
            + (f": {detalle}" if detalle else "")
        )
    except Exception:
        detener_tokenizador(contenedor)
        raise


def tokenizar(url_base: str, contenido: str) -> int:
    peticion = urllib.request.Request(
        url_base.rstrip("/") + "/tokenize",
        data=json.dumps({"content": contenido}, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(peticion, timeout=60) as respuesta:
        datos = json.loads(respuesta.read().decode("utf-8"))
    tokens = datos.get("tokens")
    if not isinstance(tokens, list):
        raise RuntimeError("respuesta inesperada de /tokenize")
    return len(tokens)


def _leer_hasta(
    proceso: subprocess.Popen,
    buffer: bytes,
    respuestas: dict[int, dict],
    lineas_crudas: dict[int, str],
    ids: tuple[int, ...],
) -> bytes:
    fd_salida = proceso.stdout.fileno()
    limite = time.monotonic() + TIMEOUT_MCP
    while time.monotonic() < limite and any(i not in respuestas for i in ids):
        listos, _, _ = select.select([fd_salida], [], [], 1)
        if not listos:
            if proceso.poll() is not None:
                break
            continue
        trozo = os.read(fd_salida, 65536)
        if not trozo:
            break
        buffer += trozo
        while b"\n" in buffer:
            crudo, buffer = buffer.split(b"\n", 1)
            texto = crudo.decode("utf-8", errors="replace").strip()
            if not texto:
                continue
            try:
                datos = json.loads(texto)
            except json.JSONDecodeError:
                continue
            if isinstance(datos, dict) and isinstance(datos.get("id"), int):
                respuestas[datos["id"]] = datos
                lineas_crudas[datos["id"]] = texto
    return buffer


def ejecutar_mcp(obscura_dir: Path, slim: bool) -> dict:
    comando = [
        "docker",
        "run",
        "--rm",
        "-i",
        "--network",
        "none",
        "--read-only",
        "--cap-drop",
        "ALL",
        "--security-opt",
        "no-new-privileges:true",
        "--pids-limit",
        "128",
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
        "-v",
        f"{obscura_dir}:/opt/obscura:ro",
        "--entrypoint",
        "/opt/obscura/obscura",
        IMAGEN_DISTROLESS,
        "mcp",
    ]
    if slim:
        comando.append("--slim")

    proceso = subprocess.Popen(
        comando,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        bufsize=0,
    )
    assert proceso.stdin is not None and proceso.stdout is not None
    respuestas: dict[int, dict] = {}
    lineas_crudas: dict[int, str] = {}
    buffer = b""

    def enviar(mensaje: dict) -> None:
        proceso.stdin.write(
            (json.dumps(mensaje, ensure_ascii=False) + "\n").encode("utf-8")
        )
        proceso.stdin.flush()

    enviar(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "medir-esquema-mcp", "version": "1"},
            },
        }
    )
    buffer = _leer_hasta(proceso, buffer, respuestas, lineas_crudas, (1,))
    if 1 in respuestas:
        enviar({"jsonrpc": "2.0", "method": "notifications/initialized"})
        enviar({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        buffer = _leer_hasta(proceso, buffer, respuestas, lineas_crudas, (2,))

    try:
        proceso.stdin.close()
    except OSError:
        pass
    try:
        proceso.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proceso.kill()
        proceso.wait(timeout=5)
    error_stderr = (
        proceso.stderr.read().decode("utf-8", errors="replace").strip()
        if proceso.stderr
        else ""
    )

    if proceso.returncode not in (0, None) and not respuestas:
        raise RuntimeError(
            f"Obscura MCP terminó con código {proceso.returncode}: {error_stderr[:500]}"
        )
    if 1 not in respuestas or 2 not in respuestas:
        raise RuntimeError(
            "no se recibieron initialize y tools/list por stdio; "
            f"stderr: {error_stderr[:500]}"
        )

    inicializacion = respuestas[1].get("result", {})
    resultado = respuestas[2].get("result", {})
    herramientas = resultado.get("tools")
    if not isinstance(herramientas, list):
        raise RuntimeError("tools/list no devolvió una lista de herramientas")
    return {
        "inicializacion": {
            "protocolVersion": inicializacion.get("protocolVersion"),
            "serverInfo": inicializacion.get("serverInfo"),
            "capabilities": inicializacion.get("capabilities"),
        },
        "herramientas": herramientas,
        "linea_jsonrpc": lineas_crudas[2],
        "error_stderr": error_stderr,
    }


def serializar_esquema_compacto(herramientas: list) -> str:
    return json.dumps(
        {"tools": herramientas},
        ensure_ascii=False,
        separators=(",", ":"),
    )


def medir_catalogo(
    obscura_dir: Path,
    slim: bool,
    url_tokenizador: str,
    repeticiones: int,
) -> dict:
    capturas = [ejecutar_mcp(obscura_dir, slim) for _ in range(repeticiones)]
    compactos = [
        serializar_esquema_compacto(captura["herramientas"]) for captura in capturas
    ]
    huellas = [
        hashlib.sha256(compacto.encode("utf-8")).hexdigest() for compacto in compactos
    ]
    determinista = len(set(huellas)) == 1
    if not determinista:
        raise RuntimeError(
            f"el catálogo no es determinista en {repeticiones} repeticiones: {huellas}"
        )

    captura = capturas[0]
    herramientas = captura["herramientas"]
    compacto = compactos[0]
    indentado = json.dumps(
        {"tools": herramientas}, ensure_ascii=False, indent=2
    )
    linea = captura["linea_jsonrpc"]
    por_herramienta = {
        h.get("name", f"sin-nombre-{i}"): tokenizar(
            url_tokenizador,
            json.dumps(h, ensure_ascii=False, separators=(",", ":")),
        )
        for i, h in enumerate(herramientas)
    }
    tokens_esquema = tokenizar(url_tokenizador, compacto)
    tokens_indentado = tokenizar(url_tokenizador, indentado)
    tokens_linea = tokenizar(url_tokenizador, linea)
    return {
        "herramientas": len(herramientas),
        "nombres": [h.get("name") for h in herramientas],
        "tokens_esquema": tokens_esquema,
        "tokens_esquema_indentado": tokens_indentado,
        "tokens_linea_jsonrpc": tokens_linea,
        "bytes_esquema_compacto": len(compacto.encode("utf-8")),
        "bytes_linea_jsonrpc": len(linea.encode("utf-8")),
        "sha256_esquema_compacto": huellas[0],
        "porcentaje_ventana_16k": round(tokens_esquema / VENTANA_CONTEXTO * 100, 2),
        "cabe_solo_esquema_en_16k": tokens_esquema <= VENTANA_CONTEXTO,
        "tokens_por_herramienta": por_herramienta,
        "inicializacion": captura["inicializacion"],
        "repeticiones": repeticiones,
        "determinista": determinista,
        "stderr_bytes": len(captura["error_stderr"].encode("utf-8")),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Mide herramientas y tokens del esquema MCP de Obscura por stdio."
    )
    parser.add_argument(
        "--obscura-dir",
        default=os.environ.get("OBSCURA_DIR"),
        help="directorio con obscura y obscura-worker (o variable OBSCURA_DIR)",
    )
    parser.add_argument(
        "--modelo",
        default=os.environ.get("LAB_MODELO"),
        help="ruta al GGUF fijado de qwen2.5-coder:7b (o variable LAB_MODELO)",
    )
    parser.add_argument(
        "--llama-server",
        default=os.environ.get("LLAMA_SERVER"),
        help="ruta al binario llama-server (o variable LLAMA_SERVER)",
    )
    parser.add_argument(
        "--tokenizador-url",
        help="URL de un llama-server ya arrancado con el modelo fijado",
    )
    parser.add_argument(
        "--repeticiones",
        type=int,
        default=3,
        help="repeticiones de tools/list para comprobar determinismo (por defecto 3)",
    )
    parser.add_argument(
        "--salida",
        default=str(SALIDA_POR_DEFECTO),
        help="archivo JSON de salida",
    )
    args = parser.parse_args()

    if not args.obscura_dir:
        parser.error("falta --obscura-dir o OBSCURA_DIR")
    obscura_dir = Path(args.obscura_dir).resolve()
    hashes_obscura: dict[str, str] = {}
    for binario, esperado in (
        ("obscura", OBSCURA_BINARIO_SHA256),
        ("obscura-worker", OBSCURA_WORKER_SHA256),
    ):
        ruta = obscura_dir / binario
        if not ruta.is_file():
            parser.error(f"no existe {binario} en el directorio de Obscura")
        digest = sha256_archivo(ruta)
        if digest != esperado:
            raise SystemExit(
                f"SHA256 de {binario} no coincide con el fijado para "
                f"{OBSCURA_RELEASE}: {digest}"
            )
        hashes_obscura[binario] = digest
    if shutil.which("docker") is None:
        parser.error("falta docker en el PATH")
    if args.repeticiones < 1:
        parser.error("--repeticiones debe ser al menos 1")

    contenedor_tokenizador = None
    modo_tokenizador_url = bool(args.tokenizador_url)
    version_tokenizador = "desconocida en modo tokenizador-url"
    llama_sha256 = "no verificado en modo tokenizador-url"
    contencion_tokenizador = (
        "no aplica: endpoint externo indicado con --tokenizador-url"
    )
    modelo_sha256 = None
    url_tokenizador = args.tokenizador_url
    try:
        if not url_tokenizador:
            if not args.modelo or not args.llama_server:
                parser.error(
                    "indica --tokenizador-url o bien --modelo y --llama-server "
                    "(variables LAB_MODELO y LLAMA_SERVER)"
                )
            modelo = Path(args.modelo).resolve()
            binario = Path(args.llama_server).resolve()
            if not modelo.is_file():
                parser.error("no existe el archivo del modelo")
            if not binario.is_file():
                parser.error("no existe el binario llama-server")
            modelo_sha256 = sha256_archivo(modelo)
            if modelo_sha256 != MODELO_SHA256:
                raise SystemExit(
                    "SHA256 del modelo no coincide con el fijado para "
                    f"{MODELO_ID}: {modelo_sha256}"
                )
            llama_sha256 = sha256_archivo(binario)
            if llama_sha256 != LLAMA_SERVER_SHA256:
                raise SystemExit(
                    "SHA256 de llama-server no coincide con el fijado: "
                    f"{llama_sha256}"
                )
            version_tokenizador = version_llama_server(binario)
            contenedor_tokenizador = arrancar_tokenizador(binario, modelo)
            url_tokenizador = contenedor_tokenizador["url"]
            contencion_tokenizador = (
                "docker run en una red interna sin ruta a Internet ni al host, "
                "sin puertos publicados, --read-only, --cap-drop ALL, "
                "no-new-privileges, uid/gid del usuario local, pids_limit 128, "
                "mem_limit 8g y tmpfs para /tmp; el host consulta el endpoint "
                "por la IP interna de esa red"
            )

        if not url_tokenizador:
            raise SystemExit("no hay tokenizador disponible")
        # Comprobación mínima de que el endpoint responde.
        if tokenizar(url_tokenizador, "hola") <= 0:
            raise SystemExit("el tokenizador devolvió cero tokens para una prueba")

        fecha = ahora_utc()
        completo = medir_catalogo(
            obscura_dir, False, url_tokenizador, args.repeticiones
        )
        slim = medir_catalogo(obscura_dir, True, url_tokenizador, args.repeticiones)

        menos_herr = completo["herramientas"] - slim["herramientas"]
        menos_tokens = completo["tokens_esquema"] - slim["tokens_esquema"]
        datos = {
            "experimento": "2026-12-21-navegador-agente-obscura",
            "fase": "2a",
            "fecha_utc": fecha,
            "bloque": BLOQUE,
            "estado": "Parcial",
            "motivo_estado": NOTA_LIMITE_BLOQUE,
            "objetivo": (
                "Contar las herramientas del servidor MCP de Obscura por stdio "
                "con el catálogo completo y con --slim, medir los tokens del "
                "esquema con el tokenizador del modelo fijado y compararlos con "
                "la ventana de 16K."
            ),
            "modelo": {
                "id": MODELO_ID,
                "archivo": MODELO_ARCHIVO,
                "sha256": modelo_sha256 or "no verificado en modo tokenizador-url",
                "tokenizador": "llama.cpp llama-server, endpoint POST /tokenize",
                "llama_server_version": version_tokenizador,
                "llama_server_sha256": llama_sha256,
                "contencion_tokenizador": contencion_tokenizador,
                "ventana_contexto_tokens": VENTANA_CONTEXTO,
                "nota_ventana": (
                    "16K es la ventana sincronizada del modelo local en el "
                    "laboratorio; el esquema es solo una parte del prompt."
                ),
            },
            "obscura": {
                "release": OBSCURA_RELEASE,
                "binario": "obscura",
                "binario_sha256": hashes_obscura["obscura"],
                "worker": "obscura-worker",
                "worker_sha256": hashes_obscura["obscura-worker"],
                "imagen": IMAGEN_DISTROLESS,
                "transporte": "stdio",
                "contencion": (
                    "docker run con --network none, --read-only, --cap-drop ALL, "
                    "no-new-privileges, uid/gid 65532, pids_limit 128, "
                    "mem_limit 512m y tmpfs para /tmp y /var/lib/obscura"
                ),
            },
            "metodo": {
                "protocolo": (
                    "initialize (protocolVersion 2025-06-18) y espera de su "
                    "respuesta; después notifications/initialized y tools/list"
                ),
                "texto_medido": (
                    "tokens_esquema sobre el JSON compacto reconstruido como "
                    "{'tools': [...]} a partir de la lista tools de tools/list "
                    "(conserva tools y descarta otras claves de result si las "
                    "hubiera), con separadores ',' y ':', ensure_ascii=false; "
                    "se anotan también el JSON indentado y la línea JSON-RPC "
                    "completa"
                ),
                "tokenizador": (
                    "POST /tokenize de llama-server indicado con "
                    "--tokenizador-url (binario y modelo no verificados por el "
                    "script)"
                    if modo_tokenizador_url
                    else "POST /tokenize de llama-server con el GGUF fijado de "
                    f"{MODELO_ID} (SHA256 {MODELO_SHA256})"
                ),
                "repeticiones": args.repeticiones,
                "nota": (
                    "El cliente MCP puede envolver las herramientas con su "
                    "propia plantilla de chat; esta cifra mide el esquema "
                    "devuelto por el servidor, no el prompt completo de un "
                    "cliente concreto."
                ),
            },
            "resultados": {
                "completo": completo,
                "slim": slim,
            },
            "comparativa": {
                "herramientas_menos": menos_herr,
                "herramientas_reduccion_pct": round(
                    menos_herr / completo["herramientas"] * 100, 2
                ),
                "tokens_esquema_menos": menos_tokens,
                "tokens_reduccion_pct": round(
                    menos_tokens / completo["tokens_esquema"] * 100, 2
                ),
                "slim_cabe_solo_esquema_en_16k": slim["cabe_solo_esquema_en_16k"],
                "completo_cabe_solo_esquema_en_16k": completo[
                    "cabe_solo_esquema_en_16k"
                ],
            },
            "limites": [
                "La medición es de un único equipo y una única versión fijada de Obscura (v0.2.9).",
                "Solo se mide el esquema del catálogo; no mide el prompt de sistema, los resultados de herramientas ni la tarea.",
                "Un solo bloque de mediciones deja el resultado en estado Parcial.",
                "No se mide el coste en tokens de las respuestas de las herramientas ni el comportamiento del modelo con ese esquema.",
            ]
            + (
                [
                    "Esta ejecución usó --tokenizador-url: el script no verificó el binario ni el modelo del endpoint."
                ]
                if modo_tokenizador_url
                else []
            ),
        }
        salida = Path(args.salida)
        salida.parent.mkdir(parents=True, exist_ok=True)
        salida.write_text(
            json.dumps(datos, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        print(
            f"completo: {completo['herramientas']} herramientas, "
            f"{completo['tokens_esquema']} tokens ({completo['porcentaje_ventana_16k']}% de 16K)"
        )
        print(
            f"slim: {slim['herramientas']} herramientas, "
            f"{slim['tokens_esquema']} tokens ({slim['porcentaje_ventana_16k']}% de 16K)"
        )
        print(f"escrito: {salida}")
        return 0
    finally:
        detener_tokenizador(contenedor_tokenizador)


if __name__ == "__main__":
    sys.exit(main())

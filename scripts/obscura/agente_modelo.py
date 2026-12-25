#!/usr/bin/env python3
"""Lectura y formulario con el modelo local a través del cliente MCP (fase 2d).

Ejecuta cinco repeticiones de lectura estática (tres preguntas) y cinco de
formulario simple con el modelo local `qwen2.5-coder:7b` y el cliente MCP de
`agente_mcp.py`, sin modificar ese módulo. Cada tarea usa el mismo enunciado
que la fase 2b, un presupuesto de ocho llamadas a herramientas y parada tras
tres ejecuciones fallidas seguidas.

El servidor `llama-server`, el servidor de páginas y cada proceso MCP de
Obscura viven en contenedores endurecidos dentro de una red interna aislada
(`internal=true`, `gateway_mode_ipv4=isolated`). El host no tiene ruta a esa
red: las peticiones HTTP al modelo pasan por un contenedor puente efímero que
lee una petición JSON por stdin y devuelve la respuesta por stdout. Los turnos
del agente, las llamadas al modelo y el resultado de la evaluación quedan en
un JSONL nuevo; al terminar se escribe un resumen con la comprobación de
limpieza.

Uso desde la raíz del clon:
    OBSCURA_DIR=<directorio-con-obscura-y-obscura-worker> \\
    LAB_MODELO=<ruta-al-gguf-fijado> \\
    LLAMA_SERVER=<ruta-al-binario-llama-server> \\
        python3 scripts/obscura/agente_modelo.py

Variables y opciones:
    OBSCURA_DIR        directorio con los binarios verificados de Obscura v0.2.9
    LAB_MODELO         ruta al GGUF fijado de qwen2.5-coder:7b
    LLAMA_SERVER       ruta al binario llama-server fijado
    --repeticiones N   ejecuciones por tarea (por defecto 5)
    --salida RUTA      JSONL de salida (por defecto `datos/agente-modelo.jsonl`)
    --resumen RUTA     JSON de resumen (por defecto `datos/agente-modelo-resumen.json`)
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from agente_mcp import (  # noqa: E402
    ENUNCIADO_FORMULARIO,
    ENUNCIADO_LECTURA,
    HERRAMIENTAS_JUEGO,
    IMAGEN_DISTROLESS,
    IMAGEN_PAGINAS,
    MAX_CHARS,
    OBSCURA_RELEASE,
    PRESUPUESTO_TURNOS,
    RESULTADO_FORMULARIO_ESPERADO,
    URL_FORMULARIO,
    URL_LECTURA,
    ClienteMcp,
    ErrorDeEjecucion,
    arrancar_paginas,
    comprobar_docker,
    detener_contenedor,
    escribir_jsonl,
    evaluar_lectura,
    ejecutar_docker,
    redactar,
    registrar_turno,
    sha256_archivo,
    verificar_binarios,
)

RAIZ = Path(__file__).resolve().parents[2]
SALIDA_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/agente-modelo.jsonl"
)
RESUMEN_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/agente-modelo-resumen.json"
)
PAGINAS_POR_DEFECTO = (
    RAIZ
    / "docs/experimentos/2026-12-21-navegador-agente-obscura/datos/set-prueba/paginas"
)

EXPERIMENTO = "2026-12-21-navegador-agente-obscura"
FASE = "2d"
BLOQUE = "2026-12-25-1"
ESTADO = "Parcial"
MOTIVO_ESTADO = (
    "Medición de la fase 2 con modelo local en el bloque 2026-12-25-1: "
    "comprueba el comportamiento del modelo fijado con el cliente MCP; no "
    "hay una repetición independiente completa y el experimento sigue Parcial."
)

MODELO_ID = "qwen2.5-coder:7b"
MODELO_ARCHIVO = "qwen2.5-coder-7b-instruct-q4_k_m.gguf"
MODELO_SHA256 = "1664fccab734674a50763490a8c6931b70e3f2f8ec10031b54806d30e5f956b6"
LLAMA_SERVER_SHA256 = "3c7090fb24b8461565e7c93b2e9731b09b876ded1003555bdc6467366c3d3f42"
AGENTE_MCP_SHA256 = "35fea544b6aa7f0db9dc1612c3313c251f68fad2f44d0865adcaea51cf8ada1a"
VENTANA_CONTEXTO = 16384
HILOS_MODELO = 12

TIMEOUT_ARRANQUE_MODELO = 180
TIMEOUT_PUENTE = 260
TIMEOUT_MAX_MODELO_HTTP = 240
MAX_TOKENS_RESPUESTA = 512
LIMITE_CARACTERES_CONTEXTO = 36000
RECORTE_CONTEXTO = "\n[recortado para no superar la ventana de contexto]"

SISTEMA_BASE = (
    "Eres un agente que opera un navegador mediante herramientas MCP. "
    "El sitio de prueba está en http://paginas:8080/. Para llamar a una "
    "herramienta responde únicamente con un objeto JSON con las claves "
    "\"name\" y \"arguments\", sin texto alrededor. Cuando ya tengas la "
    "respuesta final, responde en texto normal y no llames a ninguna "
    "herramienta. Usa solo las herramientas disponibles según su descripción; "
    "para leer el contenido de una página puedes usar browser_markdown, para "
    "obtener referencias de campos browser_snapshot y para comprobar el "
    "resultado de un formulario usa browser_snapshot después de enviarlo. No "
    "inventes datos y "
    "responde en español. Dispones de un máximo de "
    f"{PRESUPUESTO_TURNOS} llamadas a herramientas."
)


def sistema_para(tarea: str) -> str:
    url = URL_LECTURA if tarea == "lectura" else URL_FORMULARIO
    return SISTEMA_BASE + f" La página objetivo de esta tarea es {url}."

CODIGO_PUENTE = """
import json
import sys
import urllib.error
import urllib.request

def main():
    peticion = json.load(sys.stdin)
    url = "http://modelo:8080" + peticion.get("ruta", "/v1/chat/completions")
    metodo = peticion.get("metodo", "POST")
    cuerpo = peticion.get("cuerpo")
    datos = None
    cabeceras = {}
    if metodo == "POST":
        datos = json.dumps(cuerpo, ensure_ascii=False).encode("utf-8")
        cabeceras["Content-Type"] = "application/json"
    solicitud = urllib.request.Request(
        url, data=datos, headers=cabeceras, method=metodo
    )
    try:
        with urllib.request.urlopen(
            solicitud, timeout=peticion.get("timeout", 240)
        ) as respuesta:
            bruto = respuesta.read().decode("utf-8", errors="replace")
            try:
                contenido = json.loads(bruto)
            except json.JSONDecodeError:
                contenido = bruto
            print(json.dumps(
                {"http": respuesta.status, "cuerpo": contenido},
                ensure_ascii=False,
            ))
    except urllib.error.HTTPError as error:
        bruto = error.read().decode("utf-8", errors="replace")
        print(json.dumps({"http": error.code, "cuerpo": bruto}, ensure_ascii=False))
    except Exception as error:
        print(json.dumps({"http": None, "error": str(error)}, ensure_ascii=False))

main()
"""

IPv4_NO_LOOPBACK = re.compile(r"\b(?!127\.)(?:\d{1,3}\.){3}\d{1,3}\b")
RUTA_LOCAL = re.compile(
    r"(?<![A-Za-z0-9])/(?:home|Users|tmp|root|mnt)/[^\s\"']+"
)
RUTAS_LOCALES: list[str] = []


class ErrorModelo(RuntimeError):
    """Fallo del servidor de modelo o de su puente interno."""


def ahora_utc() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def sanear(valor):
    if isinstance(valor, str):
        cadena = valor
        for ruta in sorted(RUTAS_LOCALES, key=len, reverse=True):
            if ruta:
                cadena = cadena.replace(ruta, "<ruta-local>")
        cadena = RUTA_LOCAL.sub("<ruta-local>", cadena)
        return IPv4_NO_LOOPBACK.sub("<direccion-interna>", cadena)
    if isinstance(valor, list):
        return [sanear(elemento) for elemento in valor]
    if isinstance(valor, dict):
        return {
            (sanear(clave) if isinstance(clave, str) else clave): sanear(elemento)
            for clave, elemento in valor.items()
        }
    return valor


def inspeccionar_red(red: str) -> dict:
    proceso = ejecutar_docker(
        [
            "network",
            "inspect",
            "-f",
            '{{.Internal}} {{index .Options "com.docker.network.bridge.gateway_mode_ipv4"}}',
            red,
        ],
        timeout=30,
    )
    if proceso.returncode != 0:
        raise ErrorModelo(
            "no se pudo inspeccionar la red aislada: "
            + redactar((proceso.stderr or proceso.stdout).strip())
        )
    partes = proceso.stdout.strip().split()
    return {
        "internal": bool(partes and partes[0] == "true"),
        "gateway_mode_ipv4": partes[1] if len(partes) > 1 else "",
    }


def contencion_base(red_aislada: dict) -> dict:
    return {
        "red": {
            "interna": red_aislada.get("internal") is True,
            "internal": red_aislada.get("internal") is True,
            "gateway_mode_ipv4": red_aislada.get("gateway_mode_ipv4", ""),
        },
        "descripcion": (
            "red interna aislada con gateway_mode_ipv4=isolated, sin salida a "
            "Internet ni al host; modelo, servidor de páginas y MCP en "
            "contenedores read-only, cap-drop ALL, no-new-privileges y tmpfs; "
            "el host solo habla con el modelo mediante un contenedor puente "
            "efímero conectado a la misma red"
        ),
    }


def arrancar_modelo(binario: Path, modelo: Path, red: str, nombre: str) -> None:
    bin_dir = binario.parent
    comprobar_docker(
        [
            "run",
            "-d",
            "--name",
            nombre,
            "--network",
            red,
            "--network-alias",
            "modelo",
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
            str(VENTANA_CONTEXTO),
            "-np",
            "1",
            "-t",
            str(HILOS_MODELO),
            "--no-warmup",
        ],
        timeout=60,
    )
    limite = time.monotonic() + TIMEOUT_ARRANQUE_MODELO
    while time.monotonic() < limite:
        estado = ejecutar_docker(
            ["inspect", "-f", "{{.State.Running}}", nombre], timeout=10
        )
        if estado.returncode == 0 and estado.stdout.strip() != "true":
            break
        cabecera = ejecutar_docker(["logs", "--tail", "40", nombre], timeout=10)
        texto = (cabecera.stdout or "") + (cabecera.stderr or "")
        if "listening on http://0.0.0.0:8080" in texto:
            return
        time.sleep(0.5)
    logs = ejecutar_docker(["logs", "--tail", "30", nombre], timeout=10)
    detalle = ((logs.stdout or "") + "\n" + (logs.stderr or "")).strip()[:1000]
    raise ErrorModelo(
        "llama-server no terminó de arrancar a tiempo"
        + (f": {redactar(detalle)}" if detalle else "")
    )


def llamar_puente(
    red: str, peticion: dict, nombre: str, timeout: int = TIMEOUT_PUENTE
) -> dict:
    try:
        proceso = subprocess.run(
            [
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
                "64",
                "--memory",
                "128m",
                "--user",
                "65532:65532",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,noexec,size=16m,uid=65532,gid=65532,mode=1777",
                IMAGEN_PAGINAS,
                "python3",
                "-u",
                "-c",
                CODIGO_PUENTE,
            ],
            input=json.dumps(peticion, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        detener_contenedor(nombre)
        raise ErrorModelo(f"puente del modelo: {redactar(error)}") from error
    if proceso.returncode != 0:
        detener_contenedor(nombre)
        raise ErrorModelo(
            "el puente del modelo falló: "
            + redactar((proceso.stderr or proceso.stdout).strip())
        )
    lineas = [linea for linea in proceso.stdout.splitlines() if linea.strip()]
    if not lineas:
        raise ErrorModelo("el puente del modelo no devolvió respuesta")
    try:
        return json.loads(lineas[-1])
    except json.JSONDecodeError as error:
        raise ErrorModelo(
            "respuesta no JSON del puente: " + redactar(lineas[-1])
        ) from error


def ajustar_contexto(mensajes: list[dict]) -> list[dict]:
    copia = [dict(mensaje) for mensaje in mensajes]
    total = sum(len(str(mensaje.get("content") or "")) for mensaje in copia)
    for indice in range(2, max(2, len(copia) - 1)):
        if total <= LIMITE_CARACTERES_CONTEXTO:
            break
        mensaje = copia[indice]
        contenido = mensaje.get("content")
        if not isinstance(contenido, str):
            continue
        margen = max(0, total - LIMITE_CARACTERES_CONTEXTO)
        nuevo_limite = max(600, len(contenido) - margen - 80)
        if nuevo_limite < len(contenido):
            recortado = contenido[:nuevo_limite] + RECORTE_CONTEXTO
            total += len(recortado) - len(contenido)
            mensaje["content"] = recortado
    return copia


def pedir_modelo(
    red: str, mensajes: list[dict], herramientas: list[dict], sufijo: str
) -> dict:
    cuerpo: dict = {
        "model": MODELO_ID,
        "messages": ajustar_contexto(mensajes),
        "temperature": 0,
        "max_tokens": MAX_TOKENS_RESPUESTA,
    }
    if herramientas:
        cuerpo["tools"] = herramientas
        cuerpo["tool_choice"] = "auto"
    inicio = time.perf_counter()
    respuesta = llamar_puente(
        red,
        {
            "ruta": "/v1/chat/completions",
            "cuerpo": cuerpo,
            "timeout": TIMEOUT_MAX_MODELO_HTTP,
        },
        f"obscura-puente-{sufijo}-{uuid.uuid4().hex[:6]}",
    )
    duracion_ms = round((time.perf_counter() - inicio) * 1000, 3)
    http = respuesta.get("http")
    if http != 200:
        raise ErrorModelo(
            f"llama-server respondió HTTP {http!r}: "
            + redactar(respuesta.get("cuerpo") or respuesta.get("error"))
        )
    datos = respuesta.get("cuerpo")
    if not isinstance(datos, dict):
        raise ErrorModelo("respuesta inesperada de llama-server")
    elecciones = datos.get("choices")
    if not isinstance(elecciones, list) or not elecciones:
        raise ErrorModelo("llama-server no devolvió choices")
    eleccion = elecciones[0]
    mensaje = eleccion.get("message")
    if not isinstance(mensaje, dict):
        raise ErrorModelo("la elección del modelo no contiene message")
    return {
        "duracion_ms": duracion_ms,
        "finish_reason": eleccion.get("finish_reason"),
        "usage": datos.get("usage"),
        "timings": datos.get("timings"),
        "mensaje": mensaje,
    }


def _objetos_json_en(texto: str) -> list[dict]:
    objetos: list[dict] = []
    vistas: set[str] = set()
    decodificador = json.JSONDecoder()
    indice = 0
    while indice < len(texto):
        posicion = texto.find("{", indice)
        if posicion < 0:
            break
        try:
            datos, fin = decodificador.raw_decode(texto, posicion)
        except json.JSONDecodeError:
            indice = posicion + 1
            continue
        indice = fin
        elementos = (
            [datos]
            if isinstance(datos, dict)
            else [elemento for elemento in datos if isinstance(elemento, dict)]
            if isinstance(datos, list)
            else []
        )
        for elemento in elementos:
            clave = json.dumps(elemento, ensure_ascii=False, sort_keys=True)
            if clave not in vistas:
                vistas.add(clave)
                objetos.append(elemento)
    return objetos

def normalizar_llamada(llamada: dict, indice: int, origen: str) -> dict | None:
    if not isinstance(llamada, dict):
        return None
    if "function" in llamada and isinstance(llamada["function"], dict):
        funcion = llamada["function"]
        nombre = funcion.get("name")
        argumentos = funcion.get("arguments", {})
    else:
        nombre = llamada.get("name")
        argumentos = llamada.get("arguments", llamada.get("parameters", {}))
    if not isinstance(nombre, str) or not nombre:
        return None
    if isinstance(argumentos, str):
        try:
            argumentos = json.loads(argumentos) if argumentos.strip() else {}
        except json.JSONDecodeError:
            argumentos = {"_argumentos_no_json": argumentos}
    if not isinstance(argumentos, dict):
        argumentos = {"_argumentos_invalidos": argumentos}
    return {
        "id": llamada.get("id") or f"llamada-{origen}-{indice}",
        "name": nombre,
        "arguments": argumentos,
        "origen": origen,
    }


def extraer_llamadas(mensaje: dict) -> tuple[list[dict], str]:
    nativas = mensaje.get("tool_calls")
    if isinstance(nativas, list) and nativas:
        llamadas = []
        for indice, llamada in enumerate(nativas, start=1):
            normalizada = normalizar_llamada(llamada, indice, "nativa")
            if normalizada:
                llamadas.append(normalizada)
        if llamadas:
            return llamadas, "nativa"
    contenido = mensaje.get("content")
    if isinstance(contenido, str) and contenido.strip():
        llamadas = []
        for objeto in _objetos_json_en(contenido):
            if "tool_calls" in objeto and isinstance(objeto["tool_calls"], list):
                for indice, llamada in enumerate(objeto["tool_calls"], start=1):
                    normalizada = normalizar_llamada(llamada, indice, "texto_json")
                    if normalizada:
                        llamadas.append(normalizada)
            elif "name" in objeto and (
                "arguments" in objeto or "parameters" in objeto
            ):
                normalizada = normalizar_llamada(
                    objeto, len(llamadas) + 1, "texto_json"
                )
                if normalizada:
                    llamadas.append(normalizada)
        if llamadas:
            return llamadas, "texto_json"
    return [], "ninguna"


def construir_herramientas(cliente: ClienteMcp) -> list[dict]:
    respuesta = cliente.peticion("tools/list", {})
    catalogo = respuesta.get("result", {}).get("tools")
    if not isinstance(catalogo, list):
        raise ErrorDeEjecucion("tools/list no devolvió herramientas")
    por_nombre = {
        herramienta.get("name"): herramienta
        for herramienta in catalogo
        if isinstance(herramienta, dict)
    }
    seleccion: list[dict] = []
    for nombre in HERRAMIENTAS_JUEGO:
        herramienta = por_nombre.get(nombre)
        if not herramienta:
            raise ErrorDeEjecucion(f"falta la herramienta del juego: {nombre}")
        esquema = herramienta.get("inputSchema")
        if not isinstance(esquema, dict):
            esquema = {"type": "object", "properties": {}}
        seleccion.append(
            {
                "type": "function",
                "function": {
                    "name": nombre,
                    "description": herramienta.get("description", ""),
                    "parameters": esquema,
                },
            }
        )
    return seleccion


def ejecutar_llamada(
    cliente: ClienteMcp,
    turnos: list[dict],
    llamada: dict,
) -> tuple[str, bool]:
    numero = len(turnos) + 1
    if numero > PRESUPUESTO_TURNOS:
        return "Error: presupuesto de 8 turnos agotado; llamada no ejecutada", False
    nombre = llamada["name"]
    argumentos = llamada["arguments"]
    if nombre not in HERRAMIENTAS_JUEGO:
        registro = {
            "turno": numero,
            "herramienta": nombre,
            "argumentos": argumentos,
            "ok": False,
            "duracion_ms": 0.0,
            "resultado": None,
            "error": f"herramienta fuera del juego: {nombre}",
            "origen_llamada": llamada["origen"],
            "id_llamada": llamada["id"],
        }
        turnos.append(registro)
        return f"Error: herramienta fuera del juego: {nombre}", False
    if any(clave.startswith("_argumentos_") for clave in argumentos):
        registro = {
            "turno": numero,
            "herramienta": nombre,
            "argumentos": argumentos,
            "ok": False,
            "duracion_ms": 0.0,
            "resultado": None,
            "error": "argumentos de herramienta no son un objeto JSON válido",
            "origen_llamada": llamada["origen"],
            "id_llamada": llamada["id"],
        }
        turnos.append(registro)
        return "Error: los argumentos no son un objeto JSON válido", False
    try:
        texto = registrar_turno(cliente, turnos, nombre, argumentos)
    except ErrorDeEjecucion as error:
        if turnos:
            turnos[-1]["origen_llamada"] = llamada["origen"]
            turnos[-1]["id_llamada"] = llamada["id"]
        return f"Error: {redactar(error)}", False
    texto_modelo = texto[:MAX_CHARS]
    if turnos:
        turnos[-1]["origen_llamada"] = llamada["origen"]
        turnos[-1]["id_llamada"] = llamada["id"]
        turnos[-1]["longitud_original"] = len(texto)
        turnos[-1]["truncado_para_modelo"] = len(texto) > MAX_CHARS
        turnos[-1]["resultado"] = texto_modelo
    return texto_modelo, True


def ejecutar_tarea_modelo(
    tarea: str,
    indice: int,
    obscura_dir: Path,
    red: str,
    sufijo: str,
    hashes_obscura: dict[str, str],
    hash_agente: str,
    hash_script: str,
    red_aislada: dict,
) -> dict:
    inicio = time.perf_counter()
    inicio_utc = ahora_utc()
    nombre_mcp = f"obscura-agente-modelo-mcp-{sufijo}-{tarea[:3]}-{indice}"
    cliente = None
    turnos: list[dict] = []
    pasos: list[dict] = []
    enunciado = (
        ENUNCIADO_LECTURA if tarea == "lectura" else ENUNCIADO_FORMULARIO
    )
    system_prompt = sistema_para(tarea)
    registro = {
        "experimento": EXPERIMENTO,
        "fase": FASE,
        "bloque": BLOQUE,
        "estado_resultado": ESTADO,
        "motivo_estado": MOTIVO_ESTADO,
        "fecha_utc": inicio_utc,
        "tarea": tarea,
        "ejecucion": indice,
        "modo": "modelo_local_mcp",
        "modelo": {
            "id": MODELO_ID,
            "archivo": MODELO_ARCHIVO,
            "sha256": MODELO_SHA256,
            "llama_server_sha256": LLAMA_SERVER_SHA256,
            "ventana_contexto": VENTANA_CONTEXTO,
            "hilos": HILOS_MODELO,
            "temperatura": 0,
            "max_tokens_respuesta": MAX_TOKENS_RESPUESTA,
        },
        "enunciado": enunciado,
        "system_prompt": system_prompt,
        "presupuesto_turnos": PRESUPUESTO_TURNOS,
        "herramientas_juego": HERRAMIENTAS_JUEGO,
        "herramientas_expuestas_al_modelo": [],
        "cliente": {
            "script": "scripts/obscura/agente_mcp.py",
            "sha256": hash_agente,
            "sin_modificar": hash_agente == AGENTE_MCP_SHA256,
        },
        "script": {
            "script": "scripts/obscura/agente_modelo.py",
            "sha256": hash_script,
        },
        "obscura": {
            "release": OBSCURA_RELEASE,
            "binario_sha256": hashes_obscura["obscura"],
            "worker_sha256": hashes_obscura["obscura-worker"],
            "imagen": IMAGEN_DISTROLESS,
            "transporte": "stdio",
        },
        "contencion": contencion_base(red_aislada),
        "servidor_mcp": None,
        "pasos_modelo": [],
        "turnos": [],
        "turnos_usados": 0,
        "llamadas_modelo": 0,
        "exito": False,
        "resultado": "fallida",
        "respuesta_final": None,
        "verificacion_final": None,
        "error": None,
        "duracion_ms": None,
        "fallos_seguidos": 0,
        "detencion_por_tres_fallos": False,
    }
    try:
        cliente = ClienteMcp(obscura_dir, red, nombre_mcp)
        registro["servidor_mcp"] = cliente.inicializacion
        herramientas = construir_herramientas(cliente)
        registro["herramientas_expuestas_al_modelo"] = [
            herramienta["function"]["name"] for herramienta in herramientas
        ]
        mensajes: list[dict] = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": enunciado},
        ]
        texto_final = None
        aviso_presupuesto = False
        for numero_paso in range(1, PRESUPUESTO_TURNOS + 3):
            quedan = len(turnos) < PRESUPUESTO_TURNOS
            if not quedan and not aviso_presupuesto:
                mensajes.append(
                    {
                        "role": "user",
                        "content": (
                            "Se agotó el presupuesto de 8 llamadas a "
                            "herramientas. No puedes llamar más herramientas; "
                            "responde ahora con la respuesta final en texto."
                        ),
                    }
                )
                aviso_presupuesto = True
            respuesta = pedir_modelo(
                red,
                mensajes,
                herramientas if quedan else [],
                f"{sufijo}-{tarea[:3]}-{indice}-p{numero_paso}",
            )
            mensaje = respuesta["mensaje"]
            contenido = mensaje.get("content")
            if not isinstance(contenido, str):
                contenido = "" if contenido is None else str(contenido)
            llamadas, origen = extraer_llamadas(mensaje)
            paso = {
                "paso": numero_paso,
                "duracion_ms": respuesta["duracion_ms"],
                "finish_reason": respuesta["finish_reason"],
                "usage": respuesta["usage"],
                "timings": respuesta["timings"],
                "contenido": contenido,
                "origen_llamadas": origen,
                "llamadas": llamadas,
                "herramientas_ofrecidas": len(herramientas) if quedan else 0,
            }
            pasos.append(paso)
            if not llamadas:
                texto_final = contenido
                break
            if not quedan:
                raise ErrorDeEjecucion(
                    "presupuesto de 8 llamadas agotado: el modelo respondió "
                    "con otra llamada a herramienta en lugar de la respuesta final"
                )
            if origen == "nativa":
                mensajes.append(
                    {
                        "role": "assistant",
                        "content": contenido,
                        "tool_calls": [
                            {
                                "id": llamada["id"],
                                "type": "function",
                                "function": {
                                    "name": llamada["name"],
                                    "arguments": json.dumps(
                                        llamada["arguments"], ensure_ascii=False
                                    ),
                                },
                            }
                            for llamada in llamadas
                        ],
                    }
                )
                for llamada in llamadas:
                    resultado, _ = ejecutar_llamada(cliente, turnos, llamada)
                    mensajes.append(
                        {
                            "role": "tool",
                            "tool_call_id": llamada["id"],
                            "name": llamada["name"],
                            "content": resultado,
                        }
                    )
            else:
                mensajes.append({"role": "assistant", "content": contenido})
                resultados = []
                for llamada in llamadas:
                    resultado, _ = ejecutar_llamada(cliente, turnos, llamada)
                    resultados.append(
                        f"Resultado de {llamada['name']}:\n{resultado}"
                    )
                mensajes.append(
                    {"role": "user", "content": "\n\n".join(resultados)}
                )
        if texto_final is None:
            raise ErrorDeEjecucion(
                "el modelo no produjo respuesta final dentro del presupuesto"
            )
        if tarea == "lectura":
            respuestas = evaluar_lectura(texto_final)
            exito = all(respuesta["encontrada"] for respuesta in respuestas)
            registro["respuesta_final"] = {
                "texto": texto_final,
                "respuestas": respuestas,
            }
            registro["exito"] = exito
            registro["resultado"] = "completada" if exito else "fallida"
            registro["error"] = (
                None
                if exito
                else "la respuesta final no contiene todas las evidencias esperadas"
            )
        else:
            verificacion = cliente.llamar_herramienta(
                "browser_snapshot", {"max_chars": MAX_CHARS}
            )
            texto_verificacion = verificacion["texto"]
            resultado_presente = RESULTADO_FORMULARIO_ESPERADO in texto_verificacion
            sin_errores = "Revisa los campos marcados." not in texto_verificacion
            modelo_observo_resultado = any(
                turno.get("ok")
                and turno.get("herramienta") in ("browser_snapshot", "browser_markdown")
                and RESULTADO_FORMULARIO_ESPERADO
                in str(turno.get("resultado") or "")
                for turno in turnos
            )
            exito = resultado_presente and sin_errores and modelo_observo_resultado
            registro["verificacion_final"] = {
                "herramienta": "browser_snapshot",
                "argumentos": {"max_chars": MAX_CHARS},
                "cuenta_como_turno": False,
                "resultado_esperado": RESULTADO_FORMULARIO_ESPERADO,
                "resultado_presente": resultado_presente,
                "sin_errores_validacion": sin_errores,
                "modelo_observo_resultado_en_herramientas": modelo_observo_resultado,
                "texto": texto_verificacion,
            }
            registro["respuesta_final"] = {
                "texto": texto_final,
                "resultado_esperado": RESULTADO_FORMULARIO_ESPERADO,
                "resultado_presente": resultado_presente,
                "sin_errores_validacion": sin_errores,
                "modelo_observo_resultado_en_herramientas": modelo_observo_resultado,
            }
            registro["exito"] = exito
            registro["resultado"] = "completada" if exito else "fallida"
            if exito:
                registro["error"] = None
            elif not resultado_presente:
                registro["error"] = "el resultado esperado del formulario no apareció"
            elif not sin_errores:
                registro["error"] = "el formulario mostró errores de validación"
            else:
                registro["error"] = (
                    "el modelo no comprobó el resultado con browser_snapshot "
                    "o browser_markdown después de enviar"
                )
    except Exception as error:
        registro["exito"] = False
        registro["resultado"] = "fallida"
        registro["error"] = redactar(error)
    finally:
        registro["pasos_modelo"] = pasos
        registro["llamadas_modelo"] = len(pasos)
        registro["turnos"] = turnos
        registro["turnos_usados"] = len(turnos)
        if cliente is not None:
            cliente.cerrar()
        registro["duracion_ms"] = round(
            (time.perf_counter() - inicio) * 1000, 3
        )
    return registro


def comprobar_limpieza(nombres: list[str], prefijos: list[str], red: str) -> dict:
    resultado = {
        "contenedores_restantes": [],
        "redes_restantes": [],
        "comprobaciones_fallidas": [],
        "limpio": False,
    }
    try:
        ps = ejecutar_docker(["ps", "-a", "--format", "{{.Names}}"], timeout=20)
        redes = ejecutar_docker(
            ["network", "ls", "--format", "{{.Name}}"], timeout=20
        )
        if ps.returncode != 0:
            resultado["comprobaciones_fallidas"].append("docker_ps")
        else:
            presentes = set(ps.stdout.splitlines())
            restantes = {nombre for nombre in nombres if nombre in presentes}
            for presente in presentes:
                if any(presente.startswith(prefijo) for prefijo in prefijos):
                    restantes.add(presente)
            resultado["contenedores_restantes"] = sorted(restantes)
        if redes.returncode != 0:
            resultado["comprobaciones_fallidas"].append("docker_network_ls")
        else:
            presentes = set(redes.stdout.splitlines())
            if red in presentes:
                resultado["redes_restantes"].append(red)
    except Exception as error:
        resultado["comprobaciones_fallidas"].append(redactar(error))
    resultado["limpio"] = not any(
        [
            resultado["contenedores_restantes"],
            resultado["redes_restantes"],
            resultado["comprobaciones_fallidas"],
        ]
    )
    return resultado


def resumen_completadas(registros: list[dict]) -> bool:
    return any(fila.get("exito") for fila in registros)


def escribir_json(ruta: Path, datos: dict) -> None:
    ruta.parent.mkdir(parents=True, exist_ok=True)
    ruta.write_text(
        json.dumps(sanear(datos), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def main() -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Ejecuta lectura y formulario con el modelo local y el cliente MCP "
            "de Obscura en red interna aislada."
        )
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
        help="ruta al binario llama-server fijado (o variable LLAMA_SERVER)",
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
        "--resumen",
        default=str(RESUMEN_POR_DEFECTO),
        help="archivo JSON de resumen",
    )
    parser.add_argument(
        "--paginas-dir",
        default=str(PAGINAS_POR_DEFECTO),
        help="directorio del set de páginas propio",
    )
    args = parser.parse_args()

    if not args.obscura_dir or not args.modelo or not args.llama_server:
        parser.error(
            "faltan --obscura-dir, --modelo o --llama-server "
            "(o OBSCURA_DIR, LAB_MODELO y LLAMA_SERVER)"
        )
    if args.repeticiones < 1:
        parser.error("--repeticiones debe ser al menos 1")
    if shutil.which("docker") is None:
        parser.error("falta docker en el PATH")
    obscura_dir = Path(args.obscura_dir).resolve()
    modelo = Path(args.modelo).resolve()
    binario = Path(args.llama_server).resolve()
    paginas_dir = Path(args.paginas_dir).resolve()
    if not modelo.is_file() or not binario.is_file():
        parser.error("no existe el archivo del modelo o el binario llama-server")
    if not paginas_dir.is_dir():
        parser.error("no existe el directorio de páginas")
    hashes_obscura = verificar_binarios(obscura_dir)
    modelo_sha = sha256_archivo(modelo)
    if modelo_sha != MODELO_SHA256:
        raise SystemExit(
            "SHA256 del modelo no coincide con el fijado para "
            f"{MODELO_ID}: {modelo_sha}"
        )
    llama_sha = sha256_archivo(binario)
    if llama_sha != LLAMA_SERVER_SHA256:
        raise SystemExit(
            f"SHA256 de llama-server no coincide con el fijado: {llama_sha}"
        )
    hash_agente = sha256_archivo(Path(__file__).resolve().parent / "agente_mcp.py")
    if hash_agente != AGENTE_MCP_SHA256:
        raise SystemExit(
            "SHA256 de agente_mcp.py no coincide con el fijado; no se modificó "
            f"el cliente esperado: {hash_agente}"
        )
    hash_script = sha256_archivo(Path(__file__).resolve())
    inicio_utc = ahora_utc()
    sufijo = uuid.uuid4().hex[:8]
    red = f"obscura-modelo-red-{sufijo}"
    nombre_paginas = f"obscura-modelo-paginas-{sufijo}"
    nombre_modelo = f"obscura-modelo-llama-{sufijo}"
    nombres = [nombre_paginas, nombre_modelo]
    registros: list[dict] = []
    fallos_seguidos = 0
    detenido = False
    error_global = None
    red_aislada: dict = {}
    salida = Path(args.salida).resolve()
    resumen_ruta = Path(args.resumen).resolve()
    prefijo_puente = f"obscura-puente-{sufijo}-"
    prefijo_mcp = f"obscura-agente-modelo-mcp-{sufijo}-"
    RUTAS_LOCALES.extend(
        [
            str(obscura_dir),
            str(modelo),
            str(binario),
            str(paginas_dir),
            str(Path(__file__).resolve()),
        ]
    )
    try:
        comprobar_docker(
            [
                "network",
                "create",
                "--internal",
                "--opt",
                "com.docker.network.bridge.gateway_mode_ipv4=isolated",
                red,
            ],
            timeout=30,
        )
        red_aislada = inspeccionar_red(red)
        if not (
            red_aislada.get("internal") is True
            and red_aislada.get("gateway_mode_ipv4") == "isolated"
        ):
            raise ErrorModelo(
                "la red interna no quedó con internal=true, "
                f"gateway_mode_ipv4=isolated: {red_aislada}"
            )
        arrancar_paginas(paginas_dir, red, nombre_paginas)
        arrancar_modelo(binario, modelo, red, nombre_modelo)
        for tarea in ("lectura", "formulario"):
            fallos_tarea = 0
            for indice in range(1, args.repeticiones + 1):
                registro = ejecutar_tarea_modelo(
                    tarea,
                    indice,
                    obscura_dir,
                    red,
                    sufijo,
                    hashes_obscura,
                    hash_agente,
                    hash_script,
                    red_aislada,
                )
                if registro["exito"]:
                    fallos_tarea = 0
                else:
                    fallos_tarea += 1
                registro["fallos_seguidos"] = fallos_tarea
                if fallos_tarea >= 3:
                    registro["detencion_por_tres_fallos"] = True
                    detenido = True
                registros.append(sanear(registro))
                escribir_jsonl(salida, registros)
                print(
                    f"{tarea} {indice}/{args.repeticiones}: "
                    f"{registro['resultado']} "
                    f"(turnos={registro['turnos_usados']}, "
                    f"modelo={registro['llamadas_modelo']}, "
                    f"fallos_seguidos={fallos_tarea})"
                )
                if registro["detencion_por_tres_fallos"]:
                    print(
                        f"Detenido en {tarea}: tres ejecuciones fallidas "
                        f"seguidas; se anota en {salida}"
                    )
                    break
    except Exception as error:
        error_global = redactar(error)
        print(f"Error: {error_global}", file=sys.stderr)
    finally:
        for nombre in nombres:
            detener_contenedor(nombre)
        for prefijo in (prefijo_puente, prefijo_mcp):
            try:
                sobrantes = ejecutar_docker(
                    ["ps", "-aq", "--filter", f"name={prefijo}"],
                    timeout=20,
                )
                if sobrantes.returncode == 0:
                    for identificador in sobrantes.stdout.split():
                        ejecutar_docker(["rm", "-f", identificador], timeout=20)
            except Exception:
                pass
        try:
            ejecutar_docker(["network", "rm", red], timeout=20)
        except Exception:
            pass
    limpieza = comprobar_limpieza(
        nombres, [prefijo_puente, prefijo_mcp], red
    )
    red_ok = bool(
        red_aislada.get("internal") is True
        and red_aislada.get("gateway_mode_ipv4") == "isolated"
    )
    por_tarea: dict = {}
    for tarea in ("lectura", "formulario"):
        filas = [fila for fila in registros if fila["tarea"] == tarea]
        por_tarea[tarea] = {
            "ejecuciones": len(filas),
            "completadas": sum(1 for fila in filas if fila.get("exito")),
            "turnos_usados": [fila.get("turnos_usados") for fila in filas],
            "llamadas_modelo": [fila.get("llamadas_modelo") for fila in filas],
            "detencion_por_tres_fallos": any(
                fila.get("detencion_por_tres_fallos") for fila in filas
            ),
            "errores": [fila.get("error") for fila in filas if fila.get("error")],
        }
    exito_operativo = bool(red_ok and limpieza["limpio"] and not error_global)
    medicion_completa = bool(
        len(registros) == args.repeticiones * 2 and not detenido
    )
    resumen = {
        "experimento": EXPERIMENTO,
        "fase": FASE,
        "bloque": BLOQUE,
        "estado_resultado": ESTADO,
        "motivo_estado": MOTIVO_ESTADO,
        "fecha_utc": inicio_utc,
        "fin_utc": ahora_utc(),
        "modelo": {
            "id": MODELO_ID,
            "archivo": MODELO_ARCHIVO,
            "sha256": MODELO_SHA256,
            "llama_server_sha256": LLAMA_SERVER_SHA256,
            "ventana_contexto": VENTANA_CONTEXTO,
            "hilos": HILOS_MODELO,
        },
        "cliente": {
            "script": "scripts/obscura/agente_mcp.py",
            "sha256": hash_agente,
            "sin_modificar": hash_agente == AGENTE_MCP_SHA256,
        },
        "script": {
            "script": "scripts/obscura/agente_modelo.py",
            "sha256": hash_script,
        },
        "protocolo": {
            "repeticiones_por_tarea": args.repeticiones,
            "presupuesto_turnos": PRESUPUESTO_TURNOS,
            "parada_tras_fallos_seguidos": 3,
            "enunciado_lectura": ENUNCIADO_LECTURA,
            "enunciado_formulario": ENUNCIADO_FORMULARIO,
            "url_lectura": URL_LECTURA,
            "max_chars_resultado_herramienta": MAX_CHARS,
            "nota": (
                "las llamadas al modelo usan /v1/chat/completions; se aceptan "
                "tool_calls nativos y, como respaldo del modelo fijado, un "
                "objeto JSON con name y arguments en el contenido; la "
                "verificación final del formulario es una lectura del estado "
                "de la página y no cuenta como turno del agente"
            ),
        },
        "contencion": contencion_base(red_aislada),
        "ejecuciones": len(registros),
        "completadas": sum(1 for fila in registros if fila.get("exito")),
        "por_tarea": por_tarea,
        "tareas_detenidas": [
            tarea
            for tarea, datos in por_tarea.items()
            if datos["detencion_por_tres_fallos"]
        ],
        "detencion_por_tres_fallos": detenido,
        "error": error_global,
        "limpieza": limpieza,
        "exito_operativo": exito_operativo,
        "medicion_completa": medicion_completa,
        "exito": bool(
            exito_operativo and medicion_completa and resumen_completadas(registros)
        ),
    }
    escribir_json(resumen_ruta, resumen)
    print(
        f"escrito: {salida} ({len(registros)} ejecuciones, "
        f"{resumen['completadas']} completadas); resumen: {resumen_ruta}; "
        f"red_ok={red_ok} limpieza={limpieza['limpio']}"
    )
    return 0 if resumen["exito"] else 1


if __name__ == "__main__":
    sys.exit(main())

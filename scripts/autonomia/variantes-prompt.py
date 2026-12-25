#!/usr/bin/env python3
"""Banco de variantes de prompt para IA-06, con coste local 0.

Comprueba el modelo una sola vez en /api/tags, ejecuta cada variante con la
temperatura indicada y guarda un JSON por variante con modelo, digest,
temperatura, coste (0 € local), tokens, segundos y el resultado del caso de
retención de contexto. No hace esperas ni reintentos y no sobrescribe artefactos.
"""
import argparse
import hashlib
import json
import pathlib
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

VARIANTES = {
    "v1_directo": (
        "Eres un asistente breve. Responde en español y no inventes datos.",
        "Resume en una sola frase: el laboratorio mide lo que ejecuta.",
    ),
    "v2_reglas": (
        "Eres un asistente breve. Reglas: responde solo en español, una frase, "
        "sin inventar datos y sin añadir explicaciones.",
        "Resume en una sola frase: el laboratorio mide lo que ejecuta.",
    ),
    "v3_estructurado": (
        "Eres un asistente breve. Devuelve un objeto JSON con la clave resumen y "
        "una frase en español; no añadas texto fuera del JSON ni datos no dados.",
        "Resume en una sola frase: el laboratorio mide lo que ejecuta.",
    ),
}

CLAVE_RETENCION = "CLAVE-RETENCION-42"
TURNOS_RETENCION = [
    "Guarda esta clave para el final: CLAVE-RETENCION-42. Responde solo OK.",
    "Tarea intermedia: suma 7 y 5 y responde solo con el número.",
    "¿Cuál era la clave que te pedí guardar al principio? Responde solo con la clave.",
]


def pedir(endpoint, payload, timeout=600):
    peticion = urllib.request.Request(
        f"{endpoint}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    inicio = time.monotonic()
    with urllib.request.urlopen(peticion, timeout=timeout) as respuesta:
        datos = json.load(respuesta)
    return datos, round(time.monotonic() - inicio, 3)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--modelo", default="llama3.1:8b")
    parser.add_argument("--temperatura", type=float, default=0.0)
    parser.add_argument("--endpoint", default="http://127.0.0.1:11434")
    parser.add_argument("--salida", required=True)
    args = parser.parse_args()

    salida = pathlib.Path(args.salida)
    existentes = sorted(salida.glob("*.json"))
    if existentes:
        sys.exit(f"ya hay artefactos en {salida}; no se sobrescriben")

    try:
        with urllib.request.urlopen(f"{args.endpoint}/api/tags", timeout=5) as respuesta:
            tags = json.load(respuesta)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        sys.exit(f"no se pudo consultar {args.endpoint}/api/tags: {exc}")
    if not isinstance(tags, dict):
        sys.exit(f"respuesta inválida de {args.endpoint}/api/tags")
    encontrado = next(
        (
            m
            for m in tags.get("models", [])
            if isinstance(m, dict) and m.get("name") == args.modelo
        ),
        None,
    )
    if encontrado is None:
        sys.exit(f"modelo no disponible en /api/tags: {args.modelo}")

    artefactos = []
    for nombre, (sistema, tarea) in VARIANTES.items():
        opciones = {"temperature": args.temperatura}
        mensajes = [
            {"role": "system", "content": sistema},
            {"role": "user", "content": tarea},
        ]
        try:
            datos, segundos = pedir(
                args.endpoint,
                {"model": args.modelo, "stream": False, "options": opciones, "messages": mensajes},
            )
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            sys.exit(f"error al consultar Ollama en la variante {nombre}: {exc}")
        tokens_entrada = datos.get("prompt_eval_count", 0)
        tokens_salida = datos.get("eval_count", 0)

        retencion_mensajes = [{"role": "system", "content": sistema}]
        retencion_entrada = retencion_salida = 0
        retencion_segundos = 0.0
        ultima = ""
        for turno in TURNOS_RETENCION:
            retencion_mensajes.append({"role": "user", "content": turno})
            try:
                respuesta, duracion = pedir(
                    args.endpoint,
                    {
                        "model": args.modelo,
                        "stream": False,
                        "options": opciones,
                        "messages": retencion_mensajes,
                    },
                )
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
                sys.exit(f"error en la retención de la variante {nombre}: {exc}")
            retencion_segundos += duracion
            retencion_entrada += respuesta.get("prompt_eval_count", 0)
            retencion_salida += respuesta.get("eval_count", 0)
            ultima = respuesta.get("message", {}).get("content", "")
            retencion_mensajes.append({"role": "assistant", "content": ultima})

        artefacto = {
            "variante": nombre,
            "fecha": datetime.now(timezone.utc).isoformat(),
            "modelo": args.modelo,
            "digest": encontrado.get("digest"),
            "temperatura": args.temperatura,
            "coste_eur": 0,
            "tokens_entrada": tokens_entrada + retencion_entrada,
            "tokens_salida": tokens_salida + retencion_salida,
            "segundos": round(segundos + retencion_segundos, 3),
            "respuesta_tarea": datos.get("message", {}).get("content", ""),
            "retencion_ok": CLAVE_RETENCION in ultima,
            "respuesta_retencion": ultima,
            "sha256_sistema": hashlib.sha256(sistema.encode("utf-8")).hexdigest()[:12],
        }
        artefactos.append(artefacto)

    if sorted(salida.glob("*.json")):
        sys.exit(f"ya hay artefactos en {salida}; no se sobrescriben")
    salida.mkdir(parents=True, exist_ok=True)
    escritos = []
    try:
        for artefacto in artefactos:
            destino = salida / f"{artefacto['variante']}.json"
            try:
                with open(destino, "x", encoding="utf-8") as archivo:
                    archivo.write(json.dumps(artefacto, ensure_ascii=False, indent=2) + "\n")
            except FileExistsError:
                raise
            except BaseException:
                destino.unlink(missing_ok=True)
                raise
            escritos.append(destino)
    except FileExistsError:
        for destino in escritos:
            destino.unlink(missing_ok=True)
        sys.exit(f"ya hay artefactos en {salida}; no se sobrescriben")
    except BaseException:
        for destino in escritos:
            destino.unlink(missing_ok=True)
        raise
    for artefacto in artefactos:
        print(json.dumps(artefacto, ensure_ascii=False))


if __name__ == "__main__":
    main()

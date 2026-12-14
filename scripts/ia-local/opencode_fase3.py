#!/usr/bin/env python3
"""Fase 3: tarea de dos pasos con OpenCode y modelos locales.

En un directorio temporal deja `entrada.txt`; la tarea pide leerlo, resumirlo y
escribir el resumen en `salida.txt` con herramientas. Cada ejecución se guarda
como una línea JSON: tiempo, tipos de evento, tool calls reales, si el modelo
escribió la llamada como texto y si llegó a crear el archivo de salida.

No toca repositorios ni datos reales; solo un directorio temporal.

Uso:
    ./opencode_fase3.py --modelo ollama/qwen2.5-coder:7b --repeticiones 5 \\
        --salida ~/modelos/ia-local/artefactos/opencode-fase3.jsonl
"""

from __future__ import annotations

import argparse
import collections
import json
import pathlib
import subprocess
import sys
import time

TAREA = (
    "Lee el archivo entrada.txt, resume su contenido en dos frases y escribe el "
    "resumen en salida.txt. Usa las herramientas para leer y escribir archivos."
)
TEXTO_ENTRADA = (
    "El mantenimiento de una casa se organiza por estaciones. En primavera conviene "
    "revisar los desagües y las cubiertas antes de las lluvias. En verano se pintan "
    "las fachadas y se limpian los filtros del aire. En otoño se recogen las hojas y "
    "se comprueban las calderas. En invierno se vigilan las heladas y las juntas de "
    "las ventanas. La idea es repartir el trabajo para no acumularlo en una sola "
    "época del año.\n"
)


def una_ejecucion(modelo: str, trabajo: pathlib.Path, timeout: int) -> dict:
    salida = trabajo / "salida.txt"
    if salida.exists():
        salida.unlink()
    inicio = time.monotonic()
    try:
        proc = subprocess.run(
            ["opencode", "run", "--model", modelo, "--auto", "--format", "json", TAREA],
            cwd=str(trabajo), capture_output=True, text=True, timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        return {"modelo": modelo, "timeout": True,
                "segundos": round(time.monotonic() - inicio, 1)}
    segundos = round(time.monotonic() - inicio, 1)
    tipos: collections.Counter = collections.Counter()
    textos: list[str] = []
    for linea in proc.stdout.splitlines():
        linea = linea.strip()
        if not linea.startswith("{"):
            continue
        try:
            evento = json.loads(linea)
        except json.JSONDecodeError:
            continue
        parte = evento.get("part") or {}
        tipo = parte.get("type") or evento.get("type") or "?"
        tipos[tipo] += 1
        if tipo == "text" and parte.get("text"):
            textos.append(parte["text"])
    texto = "\n".join(textos)
    llamada_como_texto = '"name"' in texto and '"arguments"' in texto
    tool_calls = sum(v for k, v in tipos.items() if "tool" in k.lower())
    contenido = salida.read_text(encoding="utf-8", errors="replace") if salida.exists() else None
    return {
        "modelo": modelo,
        "segundos": segundos,
        "codigo": proc.returncode,
        "eventos": dict(tipos),
        "tool_calls": tool_calls,
        "llamada_como_texto": llamada_como_texto,
        "salida_existe": contenido is not None,
        "salida_chars": len(contenido or ""),
        "salida": (contenido or "").strip()[:300],
        "texto_modelo": texto.strip()[:600],
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--modelo", required=True, help="p. ej. ollama/qwen2.5-coder:7b")
    p.add_argument("--repeticiones", type=int, default=5)
    p.add_argument("--parar-tras-fallos", type=int, default=3)
    p.add_argument("--timeout", type=int, default=300)
    p.add_argument("--trabajo", default="/tmp/opencode-fase3")
    p.add_argument("--salida", required=True)
    args = p.parse_args()

    trabajo = pathlib.Path(args.trabajo)
    trabajo.mkdir(parents=True, exist_ok=True)
    (trabajo / "entrada.txt").write_text(TEXTO_ENTRADA, encoding="utf-8")

    filas: list[dict] = []
    fallos = 0
    for rep in range(1, args.repeticiones + 1):
        fila = {"rep": rep, **una_ejecucion(args.modelo, trabajo, args.timeout)}
        filas.append(fila)
        hecho = fila.get("salida_existe")
        print(f"{args.modelo} rep{rep}: {fila.get('segundos')} s, "
              f"tool_calls={fila.get('tool_calls')}, texto={fila.get('llamada_como_texto')}, "
              f"salida={hecho}", file=sys.stderr)
        fallos = 0 if hecho else fallos + 1
        if fallos >= args.parar_tras_fallos and rep < args.repeticiones:
            print(f"paro tras {fallos} fallos seguidos", file=sys.stderr)
            break

    with open(args.salida, "a", encoding="utf-8") as f:
        for fila in filas:
            f.write(json.dumps({"fase": 3, "tarea": "leer-resumir-escribir", **fila},
                               ensure_ascii=False) + "\n")
    print(f"{sum(1 for f in filas if f.get('salida_existe'))}/{len(filas)} completadas",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())

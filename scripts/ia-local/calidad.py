#!/usr/bin/env python3
"""Fase 2: calidad en código, matemáticas y salida estructurada.

Para cada brazo arranca `llama-server`, manda los ítems del set y guarda una línea
JSON por ítem con la respuesta, si pasó y, en código, el error de los tests.

Sets:
- `codigo`: 20 problemas propios con tests unitarios (`datos/codigo/problemas.jsonl`).
  Pass@1: todos los asserts tienen que pasar.
- `gsm8k`: subconjunto fijo del test oficial. Se descarga en un directorio de caché,
  no se guarda el corpus en el repositorio; se compara el número final.
- `json`: 10 tareas con esquema JSON, validadas con `jsonschema`.

Uso:
    ./calidad.py --brazo 9b --modelo ~/modelos/ia-local/openset/models/9b/model.gguf \\
        --salida ~/modelos/ia-local/artefactos/calidad.jsonl --resumen calidad.csv
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import pathlib
import re
import subprocess
import sys
import tempfile
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from medir import PUERTO, esperar_salud, peticion_chat  # noqa: E402

RAIZ = pathlib.Path(__file__).resolve().parents[2]
DATOS = RAIZ / "docs/experimentos/2026-12-13-ia-local-portatil-sin-avx512/datos"
GSM8K_COMMIT = "b0bb162abedc65e1fdd8e93ed090fd7598ee68bc"
GSM8K_URL = (f"https://raw.githubusercontent.com/openai/grade-school-math/{GSM8K_COMMIT}"
             "/grade_school_math/data/test.jsonl")
GSM8K_SHA256 = "3730d312f6e3440559ace48831e51066acaca737f6eabec99bccb9e4b3c39d14"


def extraer_codigo(texto: str, nombre: str, signatura: str) -> str | None:
    limpio = re.sub(r"```[a-zA-Z0-9]*", "", texto).replace("```", "")
    lineas = limpio.splitlines()
    inicio = None
    for i, linea in enumerate(lineas):
        if re.match(rf"\s*def\s+{re.escape(nombre)}\s*\(", linea):
            inicio = i
    if inicio is None:
        # Algunos modelos devuelven solo el cuerpo, sin la línea `def`. Si no hay
        # ninguna definición, se antepone la firma pedida y se prueba igual.
        if not re.search(r"^\s*def\s+", limpio, re.M) and limpio.strip():
            cuerpo = limpio.strip("\n")
            primera = next((l for l in cuerpo.splitlines() if l.strip()), "")
            if not primera.startswith((" ", "\t")):
                cuerpo = "\n".join(("    " + l if l.strip() else l) for l in cuerpo.splitlines())
            return signatura.rstrip() + "\n" + cuerpo
        return None
    bloque = [lineas[inicio]]
    for linea in lineas[inicio + 1:]:
        if linea.strip() == "" or linea[:1] in (" ", "\t"):
            bloque.append(linea)
            continue
        break
    return "\n".join(bloque).rstrip()


def probar_codigo(codigo: str, tests: list[str]) -> tuple[bool, str]:
    programa = codigo + "\n\n" + "\n".join(tests) + "\n"
    try:
        r = subprocess.run([sys.executable, "-c", programa], capture_output=True,
                           text=True, timeout=15, cwd=tempfile.mkdtemp())
        if r.returncode == 0:
            return True, ""
        return False, (r.stderr or r.stdout).strip().splitlines()[-1][:300] if (r.stderr or r.stdout).strip() else "fallo sin traza"
    except subprocess.TimeoutExpired:
        return False, "tiempo agotado"


def ultimo_numero(texto: str) -> str | None:
    m = re.search(r"[Rr]espuesta\s*:\s*([-+]?\d[\d,]*\.?\d*)", texto)
    candidato = m.group(1) if m else None
    if candidato is None:
        numeros = re.findall(r"[-+]?\d[\d,]*\.?\d*", texto)
        candidato = numeros[-1] if numeros else None
    if candidato is None:
        return None
    return candidato.replace(",", "").rstrip(".")


def normalizar_numero(valor: str) -> str:
    valor = valor.replace(",", "").strip()
    if re.fullmatch(r"[-+]?\d+", valor):
        return str(int(valor))
    try:
        numero = float(valor)
    except ValueError:
        return valor
    if numero.is_integer():
        return str(int(numero))
    return repr(round(numero, 6))


def extraer_json(texto: str):
    limpio = re.sub(r"```[a-zA-Z0-9]*", "", texto).replace("```", "")
    buscador = json.JSONDecoder()
    idx = limpio.find("{")
    while idx != -1:
        try:
            obj, _ = buscador.raw_decode(limpio[idx:])
            return obj
        except json.JSONDecodeError:
            idx = limpio.find("{", idx + 1)
    return None


def cargar_gsm8k(cache: pathlib.Path, n: int) -> list[dict]:
    cache.parent.mkdir(parents=True, exist_ok=True)
    datos = cache.read_bytes() if cache.exists() else b""
    if not datos:
        with urllib.request.urlopen(GSM8K_URL, timeout=60) as r:
            datos = r.read()
        cache.write_bytes(datos)
    if hashlib.sha256(datos).hexdigest() != GSM8K_SHA256:
        raise SystemExit(
            f"{cache} no coincide con el SHA256 de GSM8K en el commit {GSM8K_COMMIT[:7]}; "
            "bórralo y vuelve a ejecutar para descargarlo de nuevo")
    items = []
    for i, linea in enumerate(cache.read_text(encoding="utf-8").splitlines()):
        if i >= n:
            break
        d = json.loads(linea)
        oro = d["answer"].split("####")[-1].strip()
        items.append({"id": f"gsm8k-{i}", "pregunta": d["question"], "oro": oro})
    return items


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--brazo", required=True)
    p.add_argument("--modelo", required=True)
    p.add_argument("--servidor", default=str(pathlib.Path.home() / "modelos/ia-local/openset/bin/llama-server"))
    p.add_argument("--sets", default="codigo,gsm8k,json")
    p.add_argument("--gsm8k-n", type=int, default=40)
    p.add_argument("--salida", default="calidad.jsonl")
    p.add_argument("--resumen", default="calidad-resumen.csv")
    p.add_argument("--ctx", type=int, default=4096)
    p.add_argument("--hilos", type=int, default=20)
    args = p.parse_args()

    sets = {s.strip() for s in args.sets.split(",") if s.strip()}
    problemas = [json.loads(l) for l in (DATOS / "codigo/problemas.jsonl").read_text().splitlines() if l.strip()]
    tareas_json = [json.loads(l) for l in (DATOS / "json/tareas.jsonl").read_text().splitlines() if l.strip()]
    gsm8k = cargar_gsm8k(pathlib.Path.home() / "modelos/ia-local/artefactos/gsm8k/test.jsonl", args.gsm8k_n) if "gsm8k" in sets else []

    import jsonschema  # noqa: E402

    log = open(f"calidad-servidor-{args.brazo}.log", "w")
    servidor = subprocess.Popen(
        [args.servidor, "-m", args.modelo, "-t", str(args.hilos), "-c", str(args.ctx),
         "-ub", "256", "-np", "1", "--cache-ram", "0", "--reasoning", "off",
         "--host", "127.0.0.1", "--port", str(PUERTO), "--no-webui"],
        stdout=log, stderr=subprocess.STDOUT,
    )
    filas: list[dict] = []
    try:
        if not esperar_salud():
            print("el servidor no respondió a /health", file=sys.stderr)
            return 2

        if "codigo" in sets:
            for pr in problemas:
                prompt = (f"Completa la siguiente función de Python. Devuelve solo el código de "
                          f"la función, sin explicación, sin ejemplos y sin bloques de código.\n\n"
                          f"{pr['enunciado']}\n\n{pr['signatura']}\n")
                d = peticion_chat(prompt, 400)
                codigo = extraer_codigo(d["texto"], pr["nombre"], pr["signatura"])
                if codigo is None:
                    pasa, error = False, "no se encontró la función"
                else:
                    pasa, error = probar_codigo(codigo, pr["tests"])
                filas.append({"brazo": args.brazo, "set": "codigo", "id": pr["id"],
                              "pasa": pasa, "error": error, "respuesta": d["texto"][:800]})
                print(f"codigo {pr['id']}: {'OK' if pasa else 'fallo'}", file=sys.stderr)

        if "gsm8k" in sets:
            for it in gsm8k:
                prompt = (f"Resuelve el siguiente problema paso a paso. Termina con una línea "
                          f"que diga «Respuesta: <número>».\n\n{it['pregunta']}\n")
                d = peticion_chat(prompt, 512)
                dado = ultimo_numero(d["texto"])
                pasa = dado is not None and normalizar_numero(dado) == normalizar_numero(it["oro"])
                filas.append({"brazo": args.brazo, "set": "gsm8k", "id": it["id"],
                              "pasa": pasa, "oro": it["oro"], "dado": dado,
                              "respuesta": d["texto"][:800]})
                print(f"gsm8k {it['id']}: {'OK' if pasa else 'fallo'}", file=sys.stderr)

        if "json" in sets:
            for t in tareas_json:
                prompt = f"{t['peticion']}\n\nDevuelve solo el objeto JSON, sin texto adicional ni bloques de código.\n"
                d = peticion_chat(prompt, 400)
                obj = extraer_json(d["texto"])
                if obj is None:
                    pasa, error = False, "no hay JSON válido"
                else:
                    try:
                        jsonschema.validate(obj, t["esquema"])
                        pasa, error = True, ""
                    except jsonschema.ValidationError as exc:
                        pasa, error = False, str(exc).splitlines()[0][:300]
                filas.append({"brazo": args.brazo, "set": "json", "id": t["id"],
                              "pasa": pasa, "error": error, "respuesta": d["texto"][:800]})
                print(f"json {t['id']}: {'OK' if pasa else 'fallo'}", file=sys.stderr)
    finally:
        servidor.terminate()
        try:
            servidor.wait(timeout=30)
        except subprocess.TimeoutExpired:
            servidor.kill()
        log.close()

    with open(args.salida, "a", encoding="utf-8") as f:
        for fila in filas:
            f.write(json.dumps(fila, ensure_ascii=False) + "\n")

    with open(args.resumen, "a", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        if f.tell() == 0:
            w.writerow(["brazo", "conjunto", "pasados", "total"])
        for conjunto in ("codigo", "gsm8k", "json"):
            sub = [x for x in filas if x["set"] == conjunto]
            if sub:
                w.writerow([args.brazo, conjunto, sum(1 for x in sub if x["pasa"]), len(sub)])
    return 0


if __name__ == "__main__":
    sys.exit(main())

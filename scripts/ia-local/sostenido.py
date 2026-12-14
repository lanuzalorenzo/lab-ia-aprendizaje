#!/usr/bin/env python3
"""Fase 4: generación sostenida durante cinco minutos por brazo.

Arranca el servidor, encadena peticiones de 256 tokens hasta pasar la ventana y
compara el primer minuto con el último. Escribe un JSONL por petición y un CSV
con la comparación.

Uso: ./sostenido.py --brazo nano --modelo ~/modelos/ia-local/pesos/...
"""

from __future__ import annotations

import argparse
import csv
import json
import pathlib
import statistics as st
import subprocess
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from medir import PUERTO, esperar_salud, peticion_chat, vm_hwm_mib  # noqa: E402

PROMPT = (
    "Escribe un texto seguido de unas doscientas palabras explicando cómo se organiza "
    "un proyecto de software pequeño: qué se guarda junto, qué se separa y por qué. "
    "Sin listas y sin repetir frases."
)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--brazo", required=True)
    p.add_argument("--modelo", required=True)
    p.add_argument("--servidor", default=str(pathlib.Path.home() / "modelos/ia-local/openset/bin/llama-server"))
    p.add_argument("--ventana", type=int, default=330, help="segundos de generación")
    p.add_argument("--tokens", type=int, default=256)
    p.add_argument("--hilos", type=int, default=20)
    p.add_argument("--ctx", type=int, default=4096)
    args = p.parse_args()

    # Re-ejecutar un brazo no debe duplicar filas: se quitan las suyas y se
    # conservan las de los demás. Cada petición se escribe al momento, así que un
    # fallo no pierde lo ya medido.
    salida_jsonl = pathlib.Path("sostenido.jsonl")
    previas: list[dict] = []
    if salida_jsonl.exists():
        previas = [json.loads(l) for l in salida_jsonl.read_text(encoding="utf-8").splitlines() if l.strip()]
    previas = [f for f in previas if f.get("brazo") != args.brazo]
    salida_jsonl.write_text(
        "".join(json.dumps(f, ensure_ascii=False) + "\n" for f in previas), encoding="utf-8")
    jsonl = open(salida_jsonl, "a", encoding="utf-8")

    log = open(f"sostenido-{args.brazo}.log", "w")
    servidor = subprocess.Popen(
        [args.servidor, "-m", args.modelo, "-t", str(args.hilos), "-c", str(args.ctx),
         "-ub", "256", "-np", "1", "--cache-ram", "0", "--reasoning", "off",
         "--host", "127.0.0.1", "--port", str(PUERTO), "--no-webui"],
        stdout=log, stderr=subprocess.STDOUT,
    )
    filas: list[dict] = []
    try:
        if not esperar_salud():
            print("sin salud", file=sys.stderr)
            return 2
        t0 = time.monotonic()
        while time.monotonic() - t0 < args.ventana:
            d = peticion_chat(PROMPT, args.tokens)
            fila = {
                "brazo": args.brazo,
                "t_s": round(time.monotonic() - t0, 2),
                "tokens_salida": d["tokens_salida"],
                "decode_tok_s": d["decode_tok_s"],
                "ttft_s": d["ttft_s"],
                "vm_hwm_mib": vm_hwm_mib(servidor.pid),
            }
            filas.append(fila)
            jsonl.write(json.dumps(fila, ensure_ascii=False) + "\n")
            jsonl.flush()
            print(f"{fila['t_s']:6.1f}s {fila['decode_tok_s']:5.2f} tok/s "
                  f"pico {fila['vm_hwm_mib']} MiB", file=sys.stderr)
    finally:
        jsonl.close()
        servidor.terminate()
        try:
            servidor.wait(timeout=30)
        except subprocess.TimeoutExpired:
            servidor.kill()
        log.close()
        if filas:
            primero = [f["decode_tok_s"] for f in filas if f["t_s"] <= 60]
            ultimo = [f["decode_tok_s"] for f in filas if f["t_s"] > filas[-1]["t_s"] - 60]
            if primero and ultimo:
                m1, m2 = st.median(primero), st.median(ultimo)
                with open(f"sostenido-{args.brazo}.csv", "w", newline="", encoding="utf-8") as f:
                    w = csv.writer(f)
                    w.writerow(["brazo", "peticiones", "min", "mediana_primer_minuto", "mediana_ultimo_minuto",
                                "perdida_pct", "pico_rss_MiB"])
                    w.writerow([args.brazo, len(filas), round(filas[-1]["t_s"] / 60, 1), round(m1, 2), round(m2, 2),
                                round(100 * (m1 - m2) / m1, 1), max(f["vm_hwm_mib"] for f in filas)])
                print(f"{args.brazo}: {m1:.2f} → {m2:.2f} tok/s ({100 * (m1 - m2) / m1:.1f} % de pérdida)")
    return 0


if __name__ == "__main__":
    sys.exit(main())

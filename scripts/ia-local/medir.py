#!/usr/bin/env python3
"""Mide un brazo del banco de IA local: prefill, decodificación y pico de memoria.

Arranca un `llama-server` en 127.0.0.1, le manda los prompts del set y guarda una
línea JSONL por ejecución. No usa `llama-bench`: mide el servidor real que usa un
usuario, con el contexto fijado y sin caché de prompt entre peticiones.

Uso:
    ./medir.py --brazo 9b --modelo ~/modelos/ia-local/openset/models/9b/model.gguf

Escribe en --salida un JSONL por petición y un CSV de resumen al terminar. El pico
de memoria es VmHWM del proceso servidor, leído de /proc: es el máximo de RSS desde
que arrancó, no una muestra.
"""

from __future__ import annotations

import argparse
import csv
import json
import pathlib
import subprocess
import sys
import time
import urllib.error
import urllib.request

PUERTO = 8199
HOST = "127.0.0.1"


def esperar_salud(segundos: float = 300.0) -> bool:
    limite = time.monotonic() + segundos
    while time.monotonic() < limite:
        try:
            with urllib.request.urlopen(f"http://{HOST}:{PUERTO}/health", timeout=2) as r:
                if r.status == 200:
                    return True
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            pass
        time.sleep(1.0)
    return False


def vm_hwm_mib(pid: int) -> int | None:
    try:
        for linea in pathlib.Path(f"/proc/{pid}/status").read_text().splitlines():
            if linea.startswith("VmHWM:"):
                return int(linea.split()[1]) // 1024
    except FileNotFoundError:
        return None
    return None


def peticion_chat(prompt: str, tokens: int) -> dict:
    """Una petición por el endpoint que usa un usuario: plantilla de chat y streaming.

    El primer trozo con contenido marca el primer token; la decodificación se mide
    entre el primero y el último trozo, sin contar la lectura del prompt.
    """
    cuerpo = json.dumps(
        {
            "model": "local",
            "messages": [{"role": "user", "content": prompt}],
            "max_tokens": tokens,
            "temperature": 0,
            "stream": True,
        }
    ).encode()
    req = urllib.request.Request(
        f"http://{HOST}:{PUERTO}/v1/chat/completions",
        data=cuerpo,
        headers={"Content-Type": "application/json", "Accept": "text/event-stream"},
    )
    inicio = time.monotonic()
    primero = None
    ultimo = None
    trozos = 0
    texto: list[str] = []
    tiempos: dict = {}
    with urllib.request.urlopen(req, timeout=3600) as r:
        for cruda in r:
            linea = cruda.decode("utf-8", "replace").strip()
            if not linea.startswith("data:"):
                continue
            dato = linea[5:].strip()
            if dato == "[DONE]":
                break
            try:
                ev = json.loads(dato)
            except json.JSONDecodeError:
                continue
            if "timings" in ev:
                tiempos = ev["timings"]
            opciones = ev.get("choices") or []
            if not opciones:
                continue
            delta = (opciones[0].get("delta") or {}).get("content")
            if delta:
                ahora = time.monotonic()
                if primero is None:
                    primero = ahora
                ultimo = ahora
                trozos += 1
                texto.append(delta)
    fin = time.monotonic()
    # `timings` lleva `predicted_n` (tokens generados de verdad) y
    # `predicted_per_second`, que no dependen del número de deltas del stream. Se
    # prefieren cuando llegan; el conteo de deltas queda como respaldo, tras
    # comprobar que el servidor manda un token por delta.
    n_tokens = tiempos.get("predicted_n") or trozos
    dec = tiempos.get("predicted_per_second")
    if not dec and trozos > 1 and ultimo and primero and ultimo > primero:
        dec = (trozos - 1) / (ultimo - primero)
    return {
        "tokens_prompt": tiempos.get("prompt_n"),
        "tokens_salida": n_tokens,
        "prefill_tok_s": round(tiempos.get("prompt_per_second", 0), 2) if tiempos else None,
        "decode_tok_s": round(dec, 2) if dec else 0.0,
        "ttft_s": round((primero - inicio) if primero else (fin - inicio), 3),
        "pared_s": round(fin - inicio, 3),
        "texto": "".join(texto),
    }


def peticion(prompt: str, tokens: int, ctx: int) -> dict:
    cuerpo = json.dumps(
        {
            "prompt": prompt,
            "n_predict": tokens,
            "temperature": 0,
            "top_k": 1,
            "cache_prompt": False,
            "n_probs": 0,
        }
    ).encode()
    req = urllib.request.Request(
        f"http://{HOST}:{PUERTO}/completion",
        data=cuerpo,
        headers={"Content-Type": "application/json"},
    )
    inicio = time.monotonic()
    with urllib.request.urlopen(req, timeout=3600) as r:
        datos = json.loads(r.read().decode())
    datos["pared_s"] = round(time.monotonic() - inicio, 3)
    datos["ctx"] = ctx
    return datos


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--brazo", required=True, help="nombre corto del brazo (9b, 27b, bolt, nano, qwen7b)")
    p.add_argument("--modelo", required=True, help="ruta al GGUF")
    p.add_argument("--servidor", default=str(pathlib.Path.home() / "modelos/ia-local/openset/bin/llama-server"))
    p.add_argument("--prompts", default=str(pathlib.Path(__file__).resolve().parents[2] /
                   "docs/experimentos/2026-12-13-ia-local-portatil-sin-avx512/datos/prompts/prompts24.jsonl"))
    p.add_argument("--salida", default="medidas.jsonl")
    p.add_argument("--resumen", default="resumen.csv")
    p.add_argument("--tokens", type=int, default=128)
    p.add_argument("--ctx", type=int, default=4096)
    p.add_argument("--hilos", type=int, default=20)
    p.add_argument("--repeticiones", type=int, default=1)
    p.add_argument("--limite-prompt", type=int, default=0,
                   help="corta tras N prompts; 0 = todos")
    p.add_argument("--completion", action="store_true",
                   help="usa /completion sin plantilla de chat (crudo, no es la ruta del usuario)")
    args = p.parse_args()

    prompts = [json.loads(l) for l in pathlib.Path(args.prompts).read_text().splitlines() if l.strip()]
    if args.limite_prompt:
        prompts = prompts[: args.limite_prompt]

    log = open(f"servidor-{args.brazo}.log", "w")
    servidor = subprocess.Popen(
        [
            args.servidor, "-m", args.modelo, "-t", str(args.hilos), "-c", str(args.ctx),
            "-ub", "256", "-np", "1", "--cache-ram", "0", "--ctx-checkpoints", "1",
            "--reasoning", "off", "--host", HOST, "--port", str(PUERTO), "--no-webui",
        ],
        stdout=log, stderr=subprocess.STDOUT,
    )
    try:
        if not esperar_salud():
            print("el servidor no respondió a /health", file=sys.stderr)
            return 2
        filas = []
        respuestas: list[dict] = []
        for rep in range(1, args.repeticiones + 1):
            for item in prompts:
                try:
                    if args.completion:
                        d = peticion(item["prompt"], args.tokens, args.ctx)
                        t = d.get("timings", {})
                        base = {
                            "tokens_prompt": t.get("prompt_n"),
                            "tokens_salida": t.get("predicted_n"),
                            "prefill_tok_s": round(t.get("prompt_per_second", 0), 2),
                            "decode_tok_s": round(t.get("predicted_per_second", 0), 2),
                            "ttft_s": round(t.get("prompt_ms", 0) / 1000, 3),
                            "pared_s": d["pared_s"],
                        }
                    else:
                        d = peticion_chat(item["prompt"], args.tokens)
                        base = {k: d[k] for k in
                                ("tokens_prompt", "tokens_salida", "prefill_tok_s",
                                 "decode_tok_s", "ttft_s", "pared_s")}
                        respuestas.append({"brazo": args.brazo, "id": item["id"], "rep": rep,
                                           "texto": d["texto"]})
                except Exception as exc:  # noqa: BLE001 - se registra y se sigue
                    filas.append({"brazo": args.brazo, "id": item["id"], "rep": rep, "error": repr(exc)})
                    print(f"{item['id']} rep{rep}: {exc!r}", file=sys.stderr)
                    continue
                fila = {
                    "brazo": args.brazo,
                    "modelo": pathlib.Path(args.modelo).name,
                    "id": item["id"],
                    "idioma": item.get("idioma"),
                    "rep": rep,
                    "ctx": args.ctx,
                    "endpoint": "completion" if args.completion else "chat",
                    **base,
                    "vm_hwm_mib": vm_hwm_mib(servidor.pid),
                }
                filas.append(fila)
                print(f"{fila['id']} rep{rep}: {fila['decode_tok_s']} tok/s, "
                      f"prefill {fila['prefill_tok_s']}, pico {fila['vm_hwm_mib']} MiB", file=sys.stderr)
        with open(args.salida, "a", encoding="utf-8") as f:
            for fila in filas:
                f.write(json.dumps(fila, ensure_ascii=False) + "\n")
        if respuestas:
            with open(f"respuestas-{args.brazo}.jsonl", "a", encoding="utf-8") as f:
                for r in respuestas:
                    f.write(json.dumps(r, ensure_ascii=False) + "\n")
        ok = [f for f in filas if "error" not in f]
        with open(args.resumen, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["brazo", "n", "decode_tok_s_mediana", "decode_tok_s_min", "decode_tok_s_max",
                        "prefill_tok_s_mediana", "ttft_s_mediana", "vm_hwm_mib", "salida_mediana"])
            if ok:
                dec = sorted(x["decode_tok_s"] for x in ok)
                pre = sorted(x["prefill_tok_s"] for x in ok if x["prefill_tok_s"] is not None) or [0]
                ttft = sorted(x["ttft_s"] for x in ok)
                salida = sorted(x["tokens_salida"] for x in ok)
                picos = [x["vm_hwm_mib"] for x in ok if x["vm_hwm_mib"]]
                w.writerow([args.brazo, len(ok), dec[len(dec) // 2], dec[0], dec[-1],
                            pre[len(pre) // 2], ttft[len(ttft) // 2], max(picos) if picos else "",
                            salida[len(salida) // 2]])
        print(f"{len(ok)}/{len(filas)} peticiones medidas", file=sys.stderr)
        return 0
    finally:
        servidor.terminate()
        try:
            servidor.wait(timeout=30)
        except subprocess.TimeoutExpired:
            servidor.kill()
        log.close()


if __name__ == "__main__":
    sys.exit(main())

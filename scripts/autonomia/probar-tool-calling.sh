#!/usr/bin/env bash
# Comprueba una sola vez si un modelo está en Ollama y, si está, hace una llamada
# mínima con una herramienta. No hace esperas ni reintentos y no usa coste de nube.
# Uso: ./scripts/autonomia/probar-tool-calling.sh [modelo]
# Ejemplo: ./scripts/autonomia/probar-tool-calling.sh llama3.1:8b
set -euo pipefail

MODELO=${1:-llama3.1:8b}
ENDPOINT=${OLLAMA_URL:-http://127.0.0.1:11434}
TEMPERATURA=${IA06_TEMPERATURA:-0}

TAGS=$(curl -fsS --max-time 5 "$ENDPOINT/api/tags" 2>/dev/null) || {
    python3 - "$MODELO" "$ENDPOINT" <<'PY'
import json
import sys
from datetime import datetime, timezone
modelo, endpoint = sys.argv[1:]
print(json.dumps({
    "modelo": modelo,
    "disponible": False,
    "fecha": datetime.now(timezone.utc).isoformat(),
    "coste_eur": 0,
    "error": f"no se pudo consultar {endpoint}/api/tags",
}, ensure_ascii=False, indent=2))
PY
    exit 2
}

python3 - "$MODELO" "$ENDPOINT" "$TEMPERATURA" "$TAGS" <<'PY'
import json
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

modelo, endpoint, temperatura, tags_raw = sys.argv[1:]
temperatura = float(temperatura)
try:
    tags = json.loads(tags_raw)
except json.JSONDecodeError as exc:
    print(json.dumps({
        "modelo": modelo,
        "disponible": False,
        "fecha": datetime.now(timezone.utc).isoformat(),
        "coste_eur": 0,
        "error": f"respuesta inválida de /api/tags: {exc}",
    }, ensure_ascii=False, indent=2))
    sys.exit(2)
if not isinstance(tags, dict):
    print(json.dumps({
        "modelo": modelo,
        "disponible": False,
        "fecha": datetime.now(timezone.utc).isoformat(),
        "coste_eur": 0,
        "error": "respuesta inválida de /api/tags",
    }, ensure_ascii=False, indent=2))
    sys.exit(2)
encontrado = next((m for m in tags.get("models", []) if isinstance(m, dict) and m.get("name") == modelo), None)

if encontrado is None:
    print(json.dumps({
        "modelo": modelo,
        "disponible": False,
        "fecha": datetime.now(timezone.utc).isoformat(),
        "coste_eur": 0,
        "nota": "modelo no presente en /api/tags; no se reintenta ni se espera",
    }, ensure_ascii=False))
    sys.exit(2)

detalle = encontrado.get("details") or {}
payload = {
    "model": modelo,
    "stream": False,
    "options": {"temperature": temperatura},
    "messages": [{
        "role": "user",
        "content": "Llama a la herramienta escribir_nota con el texto HOLA y no respondas con texto libre.",
    }],
    "tools": [{
        "type": "function",
        "function": {
            "name": "escribir_nota",
            "description": "Escribe una nota de texto corta.",
            "parameters": {
                "type": "object",
                "properties": {"texto": {"type": "string"}},
                "required": ["texto"],
            },
        },
    }],
}
peticion = urllib.request.Request(
    f"{endpoint}/api/chat",
    data=json.dumps(payload).encode("utf-8"),
    headers={"Content-Type": "application/json"},
    method="POST",
)
inicio = time.monotonic()
try:
    with urllib.request.urlopen(peticion, timeout=600) as respuesta:
        datos = json.load(respuesta)
except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
    print(json.dumps({
        "modelo": modelo,
        "disponible": True,
        "digest": encontrado.get("digest"),
        "temperatura": temperatura,
        "coste_eur": 0,
        "error": str(exc),
    }, ensure_ascii=False))
    sys.exit(3)
segundos = round(time.monotonic() - inicio, 3)

mensaje = datos.get("message", {})
llamadas = mensaje.get("tool_calls") or []
herramienta = llamadas[0].get("function", {}) if llamadas else {}
argumentos = herramienta.get("arguments")
if isinstance(argumentos, str):
    try:
        argumentos = json.loads(argumentos)
    except json.JSONDecodeError:
        pass

print(json.dumps({
    "modelo": modelo,
    "disponible": True,
    "digest": encontrado.get("digest"),
    "parametros": detalle.get("parameter_size"),
    "cuantizacion": detalle.get("quantization_level"),
    "temperatura": temperatura,
    "coste_eur": 0,
    "segundos": segundos,
    "tokens_entrada": datos.get("prompt_eval_count"),
    "tokens_salida": datos.get("eval_count"),
    "tool_call": bool(herramienta.get("name")),
    "herramienta": herramienta.get("name"),
    "argumentos": argumentos,
    "respuesta": mensaje.get("content"),
}, ensure_ascii=False, indent=2))
PY

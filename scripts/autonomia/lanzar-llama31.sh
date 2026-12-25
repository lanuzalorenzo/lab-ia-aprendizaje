#!/usr/bin/env bash
# Lanza una ejecución de IA-05 con llama3.1:8b en un banco y un archivo separados
# de los del experimento 2026-11-23, para no pisar sus artefactos.
# Uso: ./scripts/autonomia/lanzar-llama31.sh <n>
# Requiere haber preparado el banco con IA05_BANCO=<mismo banco> ./scripts/autonomia/preparar.sh
set -euo pipefail

N=${1:?número de ejecución}
if ! [[ "$N" =~ ^[0-9]+$ ]]; then
    echo "número de ejecución inválido: $N" >&2
    exit 2
fi
AQUI=$(cd "$(dirname "$0")" && pwd)

BANCO=${IA05_BANCO:-$HOME/.cache/ia05-banco-p21}
case "$BANCO" in
    */ia05-banco-p21) ;;
    *) echo "IA05_BANCO debe apuntar a un banco ia05-banco-p21: $BANCO" >&2; exit 2 ;;
esac
export IA05_BANCO="$BANCO"
export IA05_DESTINO=${IA05_DESTINO:-$AQUI/../../docs/experimentos/2026-12-25-llama31-autonomia/resultados}

exec "$AQUI/lanzar.sh" ollama/llama3.1:8b "$N"

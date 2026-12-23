#!/usr/bin/env bash
#
# preparar.sh
# Fase 0a del experimento 2026-12-21-navegador-agente-obscura:
# descarga, fija y verifica la release oficial de Obscura.
#
# No instala nada en el sistema ni ejecuta el navegador: descarga el archivo
# de la release fijada y su SHA256SUMS, comprueba tamaños y SHA256, verifica
# la licencia y el contenido extraido, y trabaja en un directorio temporal
# salvo que se pida conservarlo o usar una cache.
#
# Uso:
#   scripts/obscura/preparar.sh [--cache-dir DIR] [--archive ARCHIVO] [--keep]
#
#   --cache-dir DIR   Descarga o reutiliza archivo, SHA256SUMS y licencia en DIR.
#   --archive FILE    Verifica un archivo ya descargado en FILE.
#   --keep            Conserva el directorio temporal de extraccion.
#   -h, --help        Muestra esta ayuda.

set -euo pipefail

readonly PROYECTO="h4ckf0r0day/obscura"
readonly ETIQUETA="v0.2.9"
readonly ARCHIVO="obscura-x86_64-linux-stealth.tar.gz"
readonly URL_ARCHIVO="https://github.com/${PROYECTO}/releases/download/${ETIQUETA}/${ARCHIVO}"
readonly SHA256_ARCHIVO="4404ed0ca6f96152a1f57aae2dc3dd41e138da16ac5182d03cdec97a2de28d2f"
readonly BYTES_ARCHIVO="75880732"
readonly URL_SHA256SUMS="https://github.com/${PROYECTO}/releases/download/${ETIQUETA}/SHA256SUMS"
readonly SHA256_SHA256SUMS="e3c57542291e878a697ff7a0e27a381067c4474177752d6ec1c9c3c30b02597c"
readonly BYTES_SHA256SUMS="2172"
readonly URL_LICENCIA="https://raw.githubusercontent.com/${PROYECTO}/${ETIQUETA}/LICENSE"
readonly SHA256_LICENCIA="50e6751797c50dedd75ef1b8a0d9e42f5f8472e9fbce91f34718e9f97b0c780a"
readonly BYTES_LICENCIA="11324"
readonly NOMBRE_LICENCIA="LICENSE"
readonly SHA256_OBSCURA="9ff59224959a0a0940cadf7de9a132f8dd23e89bb389b835190e21195f5c259f"
readonly BYTES_OBSCURA="84999256"
readonly SHA256_WORKER="2740deaab64310247ff18bc99ba687eb118d4c0dec405eb47d099f33968680bc"
readonly BYTES_WORKER="79838288"

uso() {
    cat <<'EOF'
Uso: preparar.sh [--cache-dir DIR] [--archive ARCHIVO] [--keep]

Descarga y verifica la release fijada de Obscura:
  release v0.2.9, archivo obscura-x86_64-linux-stealth.tar.gz (render + stealth)
  SHA256 4404ed0ca6f96152a1f57aae2dc3dd41e138da16ac5182d03cdec97a2de28d2f
  tamaño 75880732 bytes, licencia Apache-2.0

Opciones:
  --cache-dir DIR  Descarga o reutiliza archivo, SHA256SUMS y licencia en DIR.
  --archive FILE   Verifica un archivo ya descargado en FILE.
  --keep           Conserva el directorio temporal de extraccion.
  -h, --help       Muestra esta ayuda.
EOF
}

requiere() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "Error: falta la herramienta obligatoria: $1" >&2
        exit 1
    fi
}

bytes_de() {
    wc -c < "$1" | tr -d '[:space:]'
}

sha256_de() {
    sha256sum "$1" | awk '{print $1}'
}

descargar() {
    local url="$1"
    local destino="$2"
    local parcial="${destino}.part"

    rm -f -- "$parcial"
    if ! curl --fail --silent --show-error --location \
        --retry 3 --retry-delay 2 --proto '=https' --proto-redir '=https' --tlsv1.2 \
        -o "$parcial" "$url"; then
        rm -f -- "$parcial"
        echo "Error: no se pudo descargar $url" >&2
        return 1
    fi
    mv -- "$parcial" "$destino"
}

verificar_sha256sums() {
    local ruta="$1"
    local bytes_real
    local sha_real

    bytes_real="$(bytes_de "$ruta")"
    if [[ "$bytes_real" != "$BYTES_SHA256SUMS" ]]; then
        echo "Error: tamaño inesperado de SHA256SUMS: $bytes_real bytes (esperado $BYTES_SHA256SUMS)" >&2
        return 1
    fi

    sha_real="$(sha256_de "$ruta")"
    if [[ "$sha_real" != "$SHA256_SHA256SUMS" ]]; then
        echo "Error: SHA256 inesperado de SHA256SUMS: $sha_real (esperado $SHA256_SHA256SUMS)" >&2
        return 1
    fi
}

hash_publicado() {
    local ruta="$1"
    local nombre="$2"
    local linea

    linea="$(awk -v archivo="$nombre" '$2 == archivo || $2 == "*" archivo { print $1; exit }' "$ruta")"
    if [[ -z "$linea" ]]; then
        echo "Error: $nombre no aparece en SHA256SUMS" >&2
        return 1
    fi
    printf '%s\n' "$linea"
}

verificar_archivo() {
    local ruta="$1"
    local bytes_real
    local sha_real
    local sha_suma

    bytes_real="$(bytes_de "$ruta")"
    if [[ "$bytes_real" != "$BYTES_ARCHIVO" ]]; then
        echo "Error: tamaño inesperado de $ARCHIVO: $bytes_real bytes (esperado $BYTES_ARCHIVO)" >&2
        return 1
    fi

    sha_real="$(sha256_de "$ruta")"
    if [[ "$sha_real" != "$SHA256_ARCHIVO" ]]; then
        echo "Error: SHA256 inesperado de $ARCHIVO: $sha_real (esperado $SHA256_ARCHIVO)" >&2
        return 1
    fi

    sha_suma="$(hash_publicado "$ruta_suma" "$ARCHIVO")" || return 1
    if [[ "$sha_suma" != "$sha_real" ]]; then
        echo "Error: SHA256 de $ARCHIVO no coincide con SHA256SUMS: $sha_real frente a $sha_suma" >&2
        return 1
    fi
}

verificar_licencia() {
    local ruta="$1"
    local bytes_real
    local sha_real

    if ! head -n 3 "$ruta" | grep -q 'Apache License'; then
        echo "Error: $ruta no empieza como la licencia Apache" >&2
        return 1
    fi
    if ! head -n 3 "$ruta" | grep -q 'Version 2.0'; then
        echo "Error: $ruta no declara la version 2.0 de Apache" >&2
        return 1
    fi

    bytes_real="$(bytes_de "$ruta")"
    if [[ "$bytes_real" != "$BYTES_LICENCIA" ]]; then
        echo "Error: tamaño inesperado de $NOMBRE_LICENCIA: $bytes_real bytes (esperado $BYTES_LICENCIA)" >&2
        return 1
    fi

    sha_real="$(sha256_de "$ruta")"
    if [[ "$sha_real" != "$SHA256_LICENCIA" ]]; then
        echo "Error: SHA256 inesperado de $NOMBRE_LICENCIA: $sha_real (esperado $SHA256_LICENCIA)" >&2
        return 1
    fi
}

verificar_binario() {
    local ruta="$1"
    local nombre="$2"
    local bytes_esperados="$3"
    local sha_esperado="$4"
    local bytes_real
    local sha_real

    if [[ ! -f "$ruta" || ! -x "$ruta" ]]; then
        echo "Error: falta el binario ejecutable $nombre tras extraer" >&2
        return 1
    fi

    bytes_real="$(bytes_de "$ruta")"
    if [[ "$bytes_real" != "$bytes_esperados" ]]; then
        echo "Error: tamaño inesperado de $nombre: $bytes_real bytes (esperado $bytes_esperados)" >&2
        return 1
    fi

    sha_real="$(sha256_de "$ruta")"
    if [[ "$sha_real" != "$sha_esperado" ]]; then
        echo "Error: SHA256 inesperado de $nombre: $sha_real (esperado $sha_esperado)" >&2
        return 1
    fi
}

directorio_cache=""
archivo_local=""
conservar=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --cache-dir)
            if [[ $# -lt 2 ]]; then
                echo "Error: --cache-dir necesita un directorio" >&2
                uso >&2
                exit 2
            fi
            directorio_cache="$2"
            shift 2
            ;;
        --cache-dir=*)
            directorio_cache="${1#*=}"
            shift
            ;;
        --archive)
            if [[ $# -lt 2 ]]; then
                echo "Error: --archive necesita un archivo" >&2
                uso >&2
                exit 2
            fi
            archivo_local="$2"
            shift 2
            ;;
        --archive=*)
            archivo_local="${1#*=}"
            shift
            ;;
        --keep)
            conservar=1
            shift
            ;;
        -h|--help)
            uso
            exit 0
            ;;
        *)
            echo "Error: opcion desconocida: $1" >&2
            uso >&2
            exit 2
            ;;
    esac
done

if [[ -n "$directorio_cache" && -n "$archivo_local" ]]; then
    echo "Error: --cache-dir y --archive son excluyentes" >&2
    exit 2
fi

requiere curl
requiere sha256sum
requiere tar
requiere grep
requiere awk
requiere wc
requiere tr
requiere head
requiere sort
requiere mktemp

trabajo="$(mktemp -d "${TMPDIR:-/tmp}/obscura-preparar.XXXXXX")"
limpiar() {
    if [[ "$conservar" -eq 1 ]]; then
        echo "Directorio temporal conservado: $trabajo" >&2
    else
        rm -rf -- "$trabajo"
    fi
}
trap limpiar EXIT

if [[ -n "$directorio_cache" ]]; then
    mkdir -p -- "$directorio_cache"
    ruta_suma="${directorio_cache}/SHA256SUMS"
    if [[ -f "$ruta_suma" ]] && ! verificar_sha256sums "$ruta_suma"; then
        echo "Aviso: SHA256SUMS en cache no es valido; se vuelve a descargar" >&2
        rm -f -- "$ruta_suma"
    fi
    if [[ ! -f "$ruta_suma" ]]; then
        if ! descargar "$URL_SHA256SUMS" "$ruta_suma" || ! verificar_sha256sums "$ruta_suma"; then
            rm -f -- "$ruta_suma"
            exit 1
        fi
    fi
else
    ruta_suma="${trabajo}/SHA256SUMS"
    if ! descargar "$URL_SHA256SUMS" "$ruta_suma" || ! verificar_sha256sums "$ruta_suma"; then
        rm -f -- "$ruta_suma"
        exit 1
    fi
fi

if [[ -n "$archivo_local" ]]; then
    if [[ ! -f "$archivo_local" ]]; then
        echo "Error: no existe el archivo $archivo_local" >&2
        exit 1
    fi
    ruta_archivo="$archivo_local"
    verificar_archivo "$ruta_archivo"
    origen_archivo="archivo local"
elif [[ -n "$directorio_cache" ]]; then
    ruta_archivo="${directorio_cache}/${ARCHIVO}"
    if [[ -f "$ruta_archivo" ]]; then
        if ! verificar_archivo "$ruta_archivo"; then
            echo "Aviso: la cache no supera la verificacion; se vuelve a descargar" >&2
            rm -f -- "$ruta_archivo"
        fi
    fi
    if [[ -f "$ruta_archivo" ]]; then
        origen_archivo="cache"
    else
        if ! descargar "$URL_ARCHIVO" "$ruta_archivo" || ! verificar_archivo "$ruta_archivo"; then
            rm -f -- "$ruta_archivo"
            exit 1
        fi
        origen_archivo="descarga"
    fi
else
    ruta_archivo="${trabajo}/${ARCHIVO}"
    if ! descargar "$URL_ARCHIVO" "$ruta_archivo" || ! verificar_archivo "$ruta_archivo"; then
        rm -f -- "$ruta_archivo"
        exit 1
    fi
    origen_archivo="descarga"
fi

if [[ -n "$directorio_cache" ]]; then
    ruta_licencia="${directorio_cache}/${NOMBRE_LICENCIA}"
    if [[ -f "$ruta_licencia" ]] && ! verificar_licencia "$ruta_licencia"; then
        echo "Aviso: la licencia en cache no es valida; se vuelve a descargar" >&2
        rm -f -- "$ruta_licencia"
    fi
    if [[ ! -f "$ruta_licencia" ]]; then
        if ! descargar "$URL_LICENCIA" "$ruta_licencia" || ! verificar_licencia "$ruta_licencia"; then
            rm -f -- "$ruta_licencia"
            exit 1
        fi
    fi
else
    ruta_licencia="${trabajo}/${NOMBRE_LICENCIA}"
    if ! descargar "$URL_LICENCIA" "$ruta_licencia" || ! verificar_licencia "$ruta_licencia"; then
        rm -f -- "$ruta_licencia"
        exit 1
    fi
fi

entradas="$(tar -tzf "$ruta_archivo" | sort)"
esperadas=$'obscura\nobscura-worker'
if [[ "$entradas" != "$esperadas" ]]; then
    echo "Error: el contenido del archivo no es el esperado (obscura y obscura-worker)" >&2
    printf 'Entradas encontradas:\n%s\n' "$entradas" >&2
    exit 1
fi

mkdir -p -- "${trabajo}/extraido"
tar -xzf "$ruta_archivo" -C "${trabajo}/extraido" --no-same-owner

verificar_binario "${trabajo}/extraido/obscura" "obscura" "$BYTES_OBSCURA" "$SHA256_OBSCURA"
verificar_binario "${trabajo}/extraido/obscura-worker" "obscura-worker" "$BYTES_WORKER" "$SHA256_WORKER"

echo "Release: ${PROYECTO} ${ETIQUETA}"
echo "Archivo: ${ARCHIVO} (${origen_archivo})"
echo "URL: ${URL_ARCHIVO}"
echo "SHA256: ${SHA256_ARCHIVO} (coincide con SHA256SUMS de la release)"
echo "Tamaño: ${BYTES_ARCHIVO} bytes"
echo "SHA256SUMS: ${BYTES_SHA256SUMS} bytes, sha256 ${SHA256_SHA256SUMS}"
echo "Licencia: Apache-2.0 (${NOMBRE_LICENCIA} verificado, ${BYTES_LICENCIA} bytes, sha256 ${SHA256_LICENCIA})"
echo "Binarios extraidos: obscura ${BYTES_OBSCURA} bytes (${SHA256_OBSCURA}); obscura-worker ${BYTES_WORKER} bytes (${SHA256_WORKER})"
echo "Version: ${ETIQUETA} fijada por tag; el binario no se ejecuta en el host (se verificara en el contenedor de la fase 0b)"
echo "OK: descarga, integridad, licencia y contenido verificados"

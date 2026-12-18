#!/bin/sh
# Prepare the Rinkhals 20261203_01 ARM uclibc rootfs (Python 3.11 + real lvgl-arm-linux-uclibc.so)
# inside kobra-screen/tools/lvgl_sim/.cache/ (gitignored).
set -eu

SIM_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SIM_DIR/../../.." && pwd)"
CACHE_DIR="$SIM_DIR/.cache"
ROOT_DIR="$CACHE_DIR/rinkhals/rinkhals"
SWU_URL="https://github.com/rinkhals-community/Rinkhals/releases/download/20261203_01/update-k2p-k3.swu"
SWU_SHA256="674aa77ab651b5848783f82132430aa054c1135266d5bb4eb9419eb92686b270"
K3_SWU_PASSWORD="U2FsdGVkX19deTfqpXHZnB5GeyQ/dtlbHjkUnwgCi+w="

SWU_PATH="${RINKHALS_SWU:-${OPEN_KOBRA_RINKHALS_SWU:-}}"
FORCE=0
DOWNLOAD=0
while [ $# -gt 0 ]; do
    case "$1" in
        --swu)
            SWU_PATH="$2"
            shift 2
            ;;
        --download)
            DOWNLOAD=1
            shift
            ;;
        --force)
            FORCE=1
            shift
            ;;
        *)
            echo "Usage: $0 [--swu /path/to/update-k2p-k3.swu] [--download] [--force]" >&2
            exit 2
            ;;
    esac
done

if [ "$FORCE" -eq 0 ] \
   && [ -x "$ROOT_DIR/usr/bin/python3" ] \
   && [ -f "$ROOT_DIR/opt/rinkhals/ui/lvgl/lvgl-arm-linux-uclibc.so" ] \
   && [ -f "$ROOT_DIR/lib/ld-uClibc.so.0" ]; then
    echo "Cache already ready: $ROOT_DIR"
    exit 0
fi

mkdir -p "$CACHE_DIR"

if [ -z "$SWU_PATH" ]; then
    for CAND in \
        "$CACHE_DIR/update-k2p-k3.swu" \
        "$REPO_ROOT/open-kobra/vendor/bundle/update-k2p-k3.swu"; do
        if [ -f "$CAND" ]; then
            SWU_PATH="$CAND"
            break
        fi
    done
fi

if [ -z "$SWU_PATH" ]; then
    if [ "$DOWNLOAD" -eq 1 ]; then
        SWU_PATH="$CACHE_DIR/update-k2p-k3.swu"
        echo "Downloading Rinkhals 20261203_01 SWU -> $SWU_PATH"
        curl -fSL "$SWU_URL" -o "$SWU_PATH"
    else
        cat >&2 <<EOF
ERROR: Rinkhals 20261203_01 SWU not found.
Provide it via --swu /path/to/update-k2p-k3.swu or RINKHALS_SWU=/path/to/update-k2p-k3.swu
(or pass --download to fetch automatically).
Download URL : $SWU_URL
Expected SHA256: $SWU_SHA256
EOF
        exit 1
    fi
fi

if [ ! -f "$SWU_PATH" ]; then
    echo "ERROR: SWU file does not exist: $SWU_PATH" >&2
    exit 1
fi

ACT_SHA=$(sha256sum "$SWU_PATH" | awk '{print $1}')
if [ "$ACT_SHA" != "$SWU_SHA256" ]; then
    echo "ERROR: SHA-256 mismatch for $SWU_PATH ($ACT_SHA != $SWU_SHA256)" >&2
    exit 1
fi

TMP_ZIP="$CACHE_DIR/swu_zip.$$"
rm -rf "$TMP_ZIP" "$CACHE_DIR/rinkhals"
mkdir -p "$TMP_ZIP" "$CACHE_DIR/rinkhals"
unzip -q -o -P "$K3_SWU_PASSWORD" "$SWU_PATH" -d "$TMP_ZIP"
tar -xzf "$TMP_ZIP/update_swu/setup.tar.gz" -C "$CACHE_DIR/rinkhals"
rm -rf "$TMP_ZIP"

if [ ! -x "$ROOT_DIR/usr/bin/python3" ] || [ ! -f "$ROOT_DIR/opt/rinkhals/ui/lvgl/lvgl-arm-linux-uclibc.so" ]; then
    echo "ERROR: Extracted SWU is missing ARM Python or lvgl-arm-linux-uclibc.so" >&2
    exit 1
fi

echo "Ready: $ROOT_DIR"

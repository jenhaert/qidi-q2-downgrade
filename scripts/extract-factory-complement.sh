#!/bin/bash
# extract-factory-complement.sh — holt das Werkskomplement aus dem offiziellen Recovery-Abbild.
#
# Das Abbild (KLP_IMG_QD_Q2_V1.0.1_<datum>_Release.img / .7z) enthaelt die Legacy-Venvs,
# klipper_mcu und den UI-Client. Dieses Skript extrahiert NUR die benoetigten Pfade und
# prueft sie gegen docs/COMPLEMENT-MANIFEST.sha256. Es laedt nichts herunter und schreibt
# nichts auf ein Geraet.
#
# Aufruf:
#   ./extract-factory-complement.sh --rootfs <rootfs.img> [--out <verzeichnis>]
#   ./extract-factory-complement.sh --image  <KLP_IMG....img> [--out <verzeichnis>]
#
# Exit: 0 extrahiert und geprueft | 1 Abbild/Pfad fehlt | 2 Werkzeug fehlt | 3 Pruefung fehlgeschlagen
set -uo pipefail

ROOTFS=""; IMAGE=""; OUT="./factory-complement"
while [ $# -gt 0 ]; do
    case "$1" in
        --rootfs) ROOTFS="${2:-}"; shift ;;
        --image)  IMAGE="${2:-}";  shift ;;
        --out)    OUT="${2:-}";    shift ;;
        -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
        *) echo "unbekanntes Argument: $1" >&2; exit 2 ;;
    esac
    shift
done

REPO="$(cd "$(dirname "$0")/.." && pwd)"
MANIFEST="$REPO/docs/COMPLEMENT-MANIFEST.sha256"
say() { printf '%-52s %s\n' "$1" "$2"; }

command -v debugfs >/dev/null 2>&1 || { echo "debugfs fehlt (Paket e2fsprogs)" >&2; exit 2; }
[ -f "$MANIFEST" ] || { echo "Manifest fehlt: $MANIFEST" >&2; exit 1; }

# Voll-Abbild: Rootfs-Partition finden. Rockchip-Abbilder sind kein ext4 am Stueck.
if [ -n "$IMAGE" ] && [ -z "$ROOTFS" ]; then
    [ -f "$IMAGE" ] || { echo "Abbild fehlt: $IMAGE" >&2; exit 1; }
    echo "== Partitionen suchen (ext4-Signatur) =="
    # Kandidaten-Offsets: 512-Byte-Sektoren, Suche nach ext4-Magic an 1024+1024 im Superblock
    found=""
    while read -r start; do
        off=$(( start * 512 ))
        py=$(python3 - "$IMAGE" "$off" <<'PY'
import sys
img, off = sys.argv[1], int(sys.argv[2])
with open(img,'rb') as f:
    f.seek(off + 1024 + 56)
    print('ext4' if f.read(2) == b'\x53\xef' else '')
PY
)
        [ "$py" = "ext4" ] && { found="$off"; break; }
    done < <(fdisk -l "$IMAGE" 2>/dev/null | awk '/^\/|^[0-9]/ {print $2}' | grep -E '^[0-9]+$' | head -20)
    [ -n "$found" ] || { echo "keine ext4-Partition gefunden — entpacke das Abbild zuerst und nutze --rootfs rootfs.img" >&2; exit 1; }
    say "Rootfs-Offset" "$found Bytes"
    ROOTFS="$OUT/.rootfs-extract-$$.img"
    mkdir -p "$OUT"
    dd if="$IMAGE" of="$ROOTFS" bs=1M skip=$(( found / 1024 / 1024 )) status=none || exit 1
fi

[ -n "$ROOTFS" ] || { echo "entweder --rootfs oder --image angeben" >&2; exit 2; }
[ -f "$ROOTFS" ] || { echo "Rootfs fehlt: $ROOTFS" >&2; exit 1; }

# Kandidatenpfade im Abbild (Werkslayout kann mks oder qidi heissen)
CANDIDATES=(
  "/home/mks/klippy-env" "/home/qidi/klippy-env"
  "/home/mks/moonraker-env" "/home/qidi/moonraker-env"
  "/home/mks/crowsnest" "/home/qidi/crowsnest"
  "/usr/local/bin/klipper_mcu" "/usr/local/bin/crowsnest"
  "/root/QIDILink-client"
)

mkdir -p "$OUT"
echo "== extrahiere (nur Dateien, keine Elternverzeichnisse) =="
ok=0
for c in "${CANDIDATES[@]}"; do
    # debugfs listet Verzeichnisse rekursiv nur ueber rdump
    if debugfs -R "stat $c" "$ROOTFS" 2>/dev/null | grep -q 'Type:'; then
        case "$c" in
          */klippy-env|*/moonraker-env|*/crowsnest|/root/QIDILink-client)
              dest="$OUT/${c##*/}"; mkdir -p "$dest"
              debugfs -R "rdump $c $dest" "$ROOTFS" >/dev/null 2>&1 && say "$c" "extrahiert nach $dest" ;;
          *)
              dest="$OUT/bin/${c##*/}"; mkdir -p "$OUT/bin"
              debugfs -R "dump $c $dest" "$ROOTFS" >/dev/null 2>&1 && say "$c" "extrahiert nach $dest" ;;
        esac
        ok=$((ok+1))
    else
        say "$c" "nicht im Abbild"
    fi
done
[ "$ok" -gt 0 ] || { echo "nichts extrahiert — falsches Abbild?" >&2; exit 1; }

chmod 755 "$OUT"/bin/* 2>/dev/null || true

echo "== gegen Manifest pruefen (nur die Dateien, die im Manifest stehen) =="
have=$(find "$OUT" -type f | head -1)
if [ -z "$have" ]; then echo "keine Dateien extrahiert" >&2; exit 3; fi
mismatch=0; checked=0
while IFS= read -r line; do
    case "$line" in SYMLINK*) continue ;; esac
    hash="${line%%  *}"; path="${line#*  }"
    base="${path#./}"
    rel="${base#home/mks/}"
    rel="${rel#home/qidi/}"
    for cand in "$OUT/$rel" "$OUT/bin/$(basename "$rel")"; do
        [ -f "$cand" ] || continue
        got=$(sha256sum "$cand" | cut -d' ' -f1)
        checked=$((checked+1))
        [ "$got" = "$hash" ] || { mismatch=$((mismatch+1)); say "ABWEICHUNG $cand" "$got"; }
        break
    done
done < <(head -800 "$MANIFEST")

say "geprueft" "$checked Dateien, Abweichungen: $mismatch"
echo
if [ "$mismatch" -gt 0 ]; then
    echo "EXTRACT status=mismatch checked=$checked mismatch=$mismatch"
    echo "Nicht auf ein Geraet kopieren. Abbildversion oder Manifest pruefen."
    exit 3
fi
echo "EXTRACT status=ok out=$OUT checked=$checked"
echo "Hinweis: Venvs sind relativ verlinkt; kopiere sie als Baum nach /home/mks/, nicht einzeln."
exit 0

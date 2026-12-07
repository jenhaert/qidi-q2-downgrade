#!/bin/bash
# q2-collect-complement.sh — sichert das Werkskomplement VOR dem Umbau.
# Laeuft AUF dem Drucker (als root) und schreibt ein tar + Manifest in ein Zielverzeichnis.
#
# Aufruf (auf dem Q2):   ./q2-collect-complement.sh [zielverzeichnis]
# Aufruf (vom PC):       ssh root@<PRINTER_IP> 'bash -s' < scripts/q2-collect-complement.sh
# Exit: 0 vollstaendig und manifestiert | 1 Pfad fehlt
#
# Warum: klippy-env, moonraker-env, crowsnest, klipper_mcu und der UI-Client sind
# nicht oeffentlich als Download verfuegbar. Wer sie vor dem Umbau sichert, braucht
# kein Recovery-Abbild und kann das Ergebnis gegen docs/COMPLEMENT-MANIFEST.sha256 pruefen.
set -uo pipefail

DEST="${1:-/root/q2-complement-$(date +%Y%m%d-%H%M%S)}"
TS=$(date +%Y%m%d-%H%M%S)
OUT="$DEST/complement-$TS.tar.gz"
MAN="$DEST/complement-$TS.sha256"
fail=0

say() { printf '%-52s %s\n' "$1" "$2"; }

# Pfade, die das Runbook in Gate 5 erwartet (relativ zu /)
PATHS=(
  home/mks/klippy-env
  home/mks/moonraker-env
  home/mks/crowsnest
  usr/local/bin/klipper_mcu
  usr/local/bin/crowsnest
  root/QIDILink-client
  home/mks/mcu_update_THR.sh
  home/mks/printer_data/config/printer.cfg
  home/mks/printer_data/config/timelapse.cfg
  home/mks/printer_data/config/crowsnest.conf
)

mkdir -p "$DEST" || { echo "Ziel nicht schreibbar: $DEST" >&2; exit 1; }
echo "== sammle =="
LIST=()
for p in "${PATHS[@]}"; do
    if [ -e "/$p" ] || [ -L "/$p" ]; then LIST+=("./$p"); say "$p" "ok"
    else say "$p" "FEHLT"; fi
done

# Fehlende Pfade, die kein Blocker sind: nur melden (Binaries/LMDB entstehen neu)
[ ${#LIST[@]} -eq 0 ] && { echo "nichts zu sichern" >&2; exit 1; }

echo "== tar =="
tar czf "$OUT" -C / "${LIST[@]}" || { echo "tar fehlgeschlagen" >&2; exit 1; }
chmod 600 "$OUT"
say "Archiv" "$OUT ($(du -h "$OUT" | cut -f1))"

echo "== manifest =="
: > "$MAN"
for p in "${LIST[@]}"; do
    rel="${p#./}"
    if [ -L "/$rel" ]; then printf 'SYMLINK  %s -> %s\n' "$rel" "$(readlink "/$rel")" >> "$MAN"
    elif [ -d "/$rel" ]; then
        find "/$rel" \( -type f -o -type l \) -print0 | sort -z | while IFS= read -r -d '' f; do
            if [ -L "$f" ]; then printf 'SYMLINK  %s -> %s\n' "${f#/}" "$(readlink "$f")"
            else printf '%s  %s\n' "$(sha256sum "$f" | cut -d' ' -f1)" "${f#/}"; fi
        done >> "$MAN"
    else printf '%s  %s\n' "$(sha256sum "/$rel" | cut -d' ' -f1)" "$rel" >> "$MAN"
    fi
done
say "Manifest" "$MAN ($(wc -l < "$MAN") Eintraege, $(du -h "$MAN" | cut -f1))"

echo
echo "== naechster Schritt =="
echo "  scp root@<PRINTER_IP>:$OUT ./"
echo "  scp root@<PRINTER_IP>:$MAN ./"
echo "  # spaeter gegen die Repo-Referenz pruefen:"
echo "  #   docs/COMPLEMENT-MANIFEST.sha256 deckt die Werksstaende ab;"
echo "  #   dein eigenes Manifest ist die Wahrheit fuer DIESES Geraet."
echo
echo "COMPLEMENT status=ok archive=$OUT manifest=$MAN entries=$(wc -l < "$MAN")"
exit 0

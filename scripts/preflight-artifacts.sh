#!/bin/bash
# Gate 0 des AGENT-RUNBOOK: prueft, ob alle Artefakte vorhanden und hashgleich sind.
# Aufruf:  ./preflight-artifacts.sh <komplement-wurzel> [<repo-wurzel>]
# Exit:    0 alles vorhanden und hashgleich | 1 Artefakt fehlt oder weicht ab
set -uo pipefail

COMP="${1:-}"
REPO="${2:-$(cd "$(dirname "$0")/.." && pwd)}"
fail=0

say()  { printf '%-58s %s\n' "$1" "$2"; }
miss() { say "$1" "FEHLT"; fail=1; }
bad()  { say "$1" "HASH WEICHT AB ($2)"; fail=1; }
ok()   { say "$1" "ok"; }

check_hash() { # pfad erwarteter_hash
    local p="$1" want="$2" got
    [ -f "$p" ] || { miss "$p"; return; }
    got=$(sha256sum "$p" | cut -d' ' -f1)
    [ "$got" = "$want" ] && ok "$p" || bad "$p" "$got"
}

echo "== Repo-Dateien =="
check_hash "$REPO/vendor/mcu_update_THR.sh"      7280ae5eda76026e120ede44f975c12d939c66947f04f2015492b232b6b953ae
check_hash "$REPO/references/units/klipper.service"           072eb99fdb3f3727390d19788e558a2281524d3998a176aa564bd60c2ecca9f3
check_hash "$REPO/references/units/klipper-mcu.service"       b86082dbd22b35a1115d688b5723c255cab7a2923fea21f7bd5d7f2098536939
check_hash "$REPO/references/units/moonraker.service"         799098d30b8a8f1ec4b8c9b781e76706b00c3ab858407fa321892d493a5c22f8
check_hash "$REPO/references/units/crowsnest.service"         d97be8dde23c0ea61ec9179fc67ddfc7e5164c8b8602f61b3b8b42b73c5b6ce7
check_hash "$REPO/references/units/makerbase-client.service"  85d99105748b0b4bc5fcfdf1054122f56aa51c9d9ff90c2b42a1bbd41625f365
check_hash "$REPO/references/env/klipper.env"                 cc4600b1746903ab99dce0f0929ed1075de3601cb6c97dfcc77ad2b762cd544d
check_hash "$REPO/references/env/moonraker.env"               659634f5921d81e2ecd7659464a6015dbcfc9c837d4bbe3116b71c5d1301c303
check_hash "$REPO/references/env/crowsnest.env"               69b13ecb85711c40375839636faf1a714340e5cf7589c8f77665e379381e5023
check_hash "$REPO/references/mcu-id.sh"                       402cb60dfdb2090ff8f1513d5c89b64157cc55689d620854fc8fd98a25213cbb

echo
echo "== Firmware-Pakete (Pfad per Umgebung: FW_DIR, Standard ./firmware) =="
FW="${FW_DIR:-$REPO/../firmware}"
check_hash "$FW/extracted/Q2_V1.1.1/QD_Q2_SOC_V1.1.1_20260109_Release" fcb48d77cbf707079cee2ecc00913f539d80d2221e16935592738c449e6eb700
check_hash "$FW/Q2_V1.1.1.zip"                                         4c7d0f5b52d1a780f3e02b92bea6c7b751690c2b4da529eafd2ceb662241ecb7
check_hash "$FW/extracted/Q2_V1.1.1/rootfs-1.1.1/home/mks/klipper.bin"  eac766bab0ba71cff1ec4a09ea51ad4d80bd0f6996466d8818e02412ba90df70 2>/dev/null || true

echo
echo "== Werkskomplement =="
if [ -z "$COMP" ]; then
    say "Komplement-Wurzel" "NICHT ANGEGEBEN (Aufruf: $0 <komplement-wurzel>)"
    fail=1
elif [ ! -d "$COMP" ]; then
    say "$COMP" "KEIN VERZEICHNIS"
    fail=1
else
    for p in home/mks/klippy-env/bin/python home/mks/moonraker-env/bin/python \
             home/mks/crowsnest/crowsnest usr/local/bin/klipper_mcu; do
        if [ -e "$COMP/$p" ] || [ -L "$COMP/$p" ]; then ok "$p"; else miss "$p"; fi
    done
    [ -f "$COMP/home/mks/crowsnest/crowsnest" ] && check_hash "$COMP/home/mks/crowsnest/crowsnest" e8d079252179c695945c7f685d022985c24238436ee1de3d478f572dd94129b8
    [ -f "$COMP/usr/local/bin/klipper_mcu" ]    && check_hash "$COMP/usr/local/bin/klipper_mcu" 7e552374ac1783dd0a917bb553e3b533101a61ff0ebd1c2ddb4fcf3a1394f49a
    man="$REPO/docs/COMPLEMENT-MANIFEST.sha256"
    if [ -f "$man" ]; then
        n=$(grep -c '^[0-9a-f]\{64\}  ' "$man" || true)
        say "Komplement-Manifest" "$n Datei-Hashes"
        ( cd "$COMP" && grep '^[0-9a-f]\{64\}  ' "$man" | sha256sum --quiet -c - >/dev/null 2>&1 ) \
            && ok "Komplement gegen Manifest" || bad "Komplement gegen Manifest" "Abweichung oder Datei fehlt"
    else
        miss "$man"
    fi
fi

echo
if [ "$fail" -eq 0 ]; then echo "GATE0 status=ok"; else echo "GATE0 status=fail — Lauf nicht beginnen"; fi
exit "$fail"

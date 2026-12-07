#!/bin/bash
# q2-detect.sh — rein lesender Entscheider fuer QIDI Q2.
# Sagt in einem Lauf, welcher Pfad fuer dieses Geraet gilt. Schreibt nichts.
#
# Aufruf:  ./q2-detect.sh [--json]
# Exit:    0 Empfehlung ermittelt | 2 Geraet nicht lesbar
#
# Umgebung: PRINTER_IP (Default: Argument --host), SSH_USER (Default: mks)
set -uo pipefail

JSON=0; HOST="${PRINTER_IP:-}"; USER_="${SSH_USER:-mks}"
while [ $# -gt 0 ]; do
    case "$1" in
        --json) JSON=1 ;;
        --host) HOST="${2:-}"; shift ;;
        --user) USER_="${2:-}"; shift ;;
        -h|--help) sed -n '2,9p' "$0"; exit 0 ;;
        *) echo "unbekanntes Argument: $1" >&2; exit 2 ;;
    esac
    shift
done
[ -n "$HOST" ] || { echo "PRINTER_IP oder --host fehlt" >&2; exit 2; }

SSH=(ssh -o BatchMode=yes -o ConnectTimeout=8 "${USER_}@${HOST}")
remote() { "${SSH[@]}" "$1" 2>/dev/null; }

# --- Zugang -----------------------------------------------------------
remote 'true' || { echo "Q2_DETECT status=fail reason=ssh-unreachable host=$HOST" >&2; exit 2; }

# --- Iststand einsammeln (ein Aufruf, damit die Last klein bleibt) ----
RAW=$(remote 'bash -s' <<'EOS'
set +e
echo "PKG=$(dpkg-query -W -f="\${db:Status-Abbrev}\${Package}=\${Version}" qidi-q2-system 2>/dev/null)"
echo "PKG_SRC=$(dpkg-query -W -f="\${db:Status-Abbrev}\${Package}=\${Version}" qd-q2-system 2>/dev/null)"
echo "MKS_LINK=$(readlink /home/mks 2>/dev/null)"
echo "MKS_DIR=$([ -d /home/mks ] && echo yes)"
echo "QIDI_CLIENT=$([ -d /home/qidi/QIDI_Client ] && echo yes)"
echo "QIDI_UNIT=$(systemctl cat qidi-client.service >/dev/null 2>&1 && echo yes)"
echo "CONFIG=$([ -f /home/mks/printer_data/config/printer.cfg ] && echo yes)"
echo "VENV_KLIPPY=$([ -x /home/mks/klippy-env/bin/python ] && echo yes)"
echo "VENV_MOONRAKER=$([ -x /home/mks/moonraker-env/bin/python ] && echo yes)"
echo "UNIT_KLIPPER=$([ -f /etc/systemd/system/klipper.service ] && echo yes)"
echo "FREE_GIB=$(df -BG --output=avail / | tail -1 | tr -dc 0-9)"
echo "WLAN_MGR=$([ -f /etc/wpa_supplicant/wpa_supplicant-wlan0.conf ] && echo wpa_supplicant; systemctl is-active dhcpcd >/dev/null 2>&1 && echo dhcpcd)"
echo "WLAN_IP=$(ip -4 -o addr show wlan0 | awk '{print $4}' | head -1)"
echo "SSH_ENABLED=$(systemctl is-enabled ssh 2>/dev/null)"
echo "SSH_ACTIVE=$(systemctl is-active ssh 2>/dev/null)"
echo "APT_LAST=$(apt-get -s update >/dev/null 2>&1 && echo ok || echo broken)"
echo "KLIPPER=$(systemctl is-active klipper 2>/dev/null)"
M=$(curl -s --max-time 6 'http://127.0.0.1:7125/printer/objects/query?mcu' | python3 -c 'import sys,json;print(json.load(sys.stdin)["result"]["status"]["mcu"].get("mcu_version",""))' 2>/dev/null)
T=$(curl -s --max-time 6 'http://127.0.0.1:7125/printer/objects/query?mcu%20THR' | python3 -c 'import sys,json;print(json.load(sys.stdin)["result"]["status"]["mcu THR"].get("mcu_version",""))' 2>/dev/null)
B=$(curl -s --max-time 6 'http://127.0.0.1:7125/printer/objects/query?mcu%20mcu_box1' | python3 -c 'import sys,json;print(json.load(sys.stdin)["result"]["status"]["mcu mcu_box1"].get("mcu_version",""))' 2>/dev/null)
echo "MCU_MAIN=$M"; echo "MCU_THR=$T"; echo "MCU_BOX=$B"
EOS
)
[ -n "$RAW" ] || { echo "Q2_DETECT status=fail reason=no-data" >&2; exit 2; }

val() { printf '%s\n' "$RAW" | grep -m1 "^$1=" | cut -d= -f2-; }

PKG=$(val PKG); PKG_SRC=$(val PKG_SRC); MKS_LINK=$(val MKS_LINK); MKS_DIR=$(val MKS_DIR)
QIDI_CLIENT=$(val QIDI_CLIENT); QIDI_UNIT=$(val QIDI_UNIT); CONFIG=$(val CONFIG)
VK=$(val VENV_KLIPPY); VM=$(val VENV_MOONRAKER); UK=$(val UNIT_KLIPPER); FREE=$(val FREE_GIB)
WLAN=$(val WLAN_MGR); WIP=$(val WLAN_IP); SSH_E=$(val SSH_ENABLED); SSH_A=$(val SSH_ACTIVE)
APT=$(val APT_LAST); KLP=$(val KLIPPER); MM=$(val MCU_MAIN); MT=$(val MCU_THR); MB=$(val MCU_BOX)

# --- Layout bestimmen: echtes /home/mks schlaegt jeden Altlast-Marker --
if [ "$MKS_DIR" = "yes" ] && [ -z "$MKS_LINK" ]; then LAYOUT=legacy_mks
elif [ "$MKS_LINK" = "/home/qidi" ] || [ "$QIDI_CLIENT" = "yes" ] || [ "$QIDI_UNIT" = "yes" ]; then LAYOUT=q2_112
else LAYOUT=unknown; fi

# --- Komplement -------------------------------------------------------
COMPLETE=yes
for v in VK VM UK; do eval "t=\$$v"; [ "$t" = "yes" ] || COMPLETE=no; done

# --- Empfehlung -------------------------------------------------------
if [ "$LAYOUT" = "legacy_mks" ] && [[ "$PKG" == ii*qidi-q2-system=1.1.1* ]] && [ "$COMPLETE" = "yes" ] && [ "$KLP" = "active" ]; then
    PATH_REC=fertig
elif [ "$LAYOUT" = "q2_112" ]; then
    if [ "$COMPLETE" = "yes" ]; then PATH_REC=in-band
    else PATH_REC=in-band-komplement-fehlt; fi
elif [ "$LAYOUT" = "legacy_mks" ]; then PATH_REC=legacy-reparieren
else PATH_REC=unklar; fi

if [ "$JSON" = "1" ]; then
    python3 - "$LAYOUT" "$PATH_REC" "$PKG" "$PKG_SRC" "$MKS_LINK" "$COMPLETE" \
        "$MM" "$MT" "$MB" "$FREE" "$WLAN" "$WIP" "$SSH_E" "$SSH_A" "$APT" "$KLP" <<'PY'
import json,sys
k=["layout","empfehlung","paket","quellpaket","mks_link","komplement_vollstaendig",
   "mcu_main","mcu_thr","mcu_box","frei_gib","wlan_dienste","wlan_ip","ssh_enabled","ssh_active","apt","klipper"]
print(json.dumps(dict(zip(k,sys.argv[1:])),indent=2,ensure_ascii=False))
PY
else
    cat <<EOF
Q2-DETECT

  Layout              : $LAYOUT            (mks_link='$MKS_LINK', mks_dir=$MKS_DIR, qidi_client=$QIDI_CLIENT, qidi_unit=$QIDI_UNIT)
  Paket               : ${PKG:-<keins>}
  Quellpaket          : ${PKG_SRC:-<keins>}
  Konfiguration       : printer.cfg=$CONFIG
  Komplement          : vollstaendig=$COMPLETE (klippy-env=$VK, moonraker-env=$VM, klipper.service=$UK)
  MCUs                : main=${MM:-?} thr=${MT:-?} box=${MB:-?}
  Platz frei          : ${FREE} GiB
  WLAN                : $WLAN ip=${WIP:-<keine>}
  SSH                 : enabled=$SSH_E active=$SSH_A
  apt                 : $APT
  Klipper             : $KLP

EMPFEHLUNG: $PATH_REC
EOF
    case "$PATH_REC" in
      in-band) echo "  -> AGENT-RUNBOOK.md ab Gate 1. Komplement zuerst mit scripts/q2-collect-complement.sh sichern." ;;
      in-band-komplement-fehlt) echo "  -> AGENT-RUNBOOK.md Gate 0: Komplement aus Abbild/Geraet beschaffen (docs/PREREQUISITES.md)." ;;
      legacy-reparieren) echo "  -> 1.1.1-Paket da, aber Umgebung unvollstaendig: Runbook Gate 5 erneut ausfuehren." ;;
      fertig) echo "  -> Nichts zu tun. Optional Superuser-AIO (aio_menu.sh, Menue 1)." ;;
      *) echo "  -> Zustand unklar: keinen Schreibvorgang beginnen, Iststand melden." ;;
    esac
fi

echo "Q2_DETECT status=ok layout=$LAYOUT empfehlung=$PATH_REC komplement=$COMPLETE"
exit 0

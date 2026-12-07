#!/bin/bash
# q2-downgrade.sh — AGENT-RUNBOOK.md als ausfuehrbares Werkzeug.
# Fuehrt den Downgrade QIDI Q2 01.01.02.04 -> 1.1.1 aus, Gate fuer Gate, mit
# Vorpruefung, Zustandsdatei und Wiederaufnahme. Laeuft auf dem PC, arbeitet per SSH.
#
#   ./q2-downgrade.sh --host <IP> --dry-run            # zeigt nur, was passieren wuerde
#   ./q2-downgrade.sh --host <IP> --yes                # bis Gate 8 ohne MCU-Flash
#   ./q2-downgrade.sh --host <IP> --yes --flash-mcus   # zusaetzlich Mainboard+Toolhead
#   ./q2-downgrade.sh --host <IP> --yes --resume       # nach Abbruch weiter
#
# Exit: 0 abgenommen | 1 Vorbedingung fehlt | 2 Zugang fehlt | 3 Gate fehlgeschlagen
set -uo pipefail

HOST=""; USER_="${SSH_USER:-mks}"; DRY=0; YES=0; RESUME=0; FLASH=0
DEB="/root/QD_Q2_SOC_V1.1.1_20260109_Release"
COMP="${COMPLEMENT_DIR:-}"
STATE="${STATE_FILE:-./state/run.json}"
START_GATE="${START_GATE:-1}"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$SCRIPT_DIR/.." && pwd)"

while [ $# -gt 0 ]; do
    case "$1" in
        --host) HOST="${2:-}"; shift ;;
        --user) USER_="${2:-}"; shift ;;
        --deb) DEB="${2:-}"; shift ;;
        --complement) COMP="${2:-}"; shift ;;
        --state) STATE="${2:-}"; shift ;;
        --from-gate) START_GATE="${2:-}"; shift ;;
        --dry-run) DRY=1 ;;
        --yes) YES=1 ;;
        --resume) RESUME=1 ;;
        --flash-mcus) FLASH=1 ;;
        -h|--help) sed -n '2,14p' "$0"; exit 0 ;;
        *) echo "unbekanntes Argument: $1" >&2; exit 2 ;;
    esac
    shift
done
[ -n "$HOST" ] || { echo "--host <IP> fehlt" >&2; exit 2; }
if [ "$DRY" -eq 0 ] && [ "$YES" -eq 0 ]; then
    echo "Schreibende Laeufe brauchen --yes (oder --dry-run zum Ansehen)." >&2; exit 2
fi

SOCKET="${SSH_SOCKET:-}"
SSH=(ssh -o BatchMode=yes -o ConnectTimeout=10)
[ -n "$SOCKET" ] && SSH+=(-o "ControlPath=$SOCKET")
TARGET="${USER_}@${HOST}"

step() { printf '\n\033[1m== Gate %s — %s ==\033[0m\n' "$1" "$2"; }
say()  { printf '  %-52s %s\n' "$1" "${2:-}"; }
ok()   { say "$1" "ok"; }
fail() { say "$1" "FEHLGESCHLAGEN"; echo "HALT gate=$GATE reason=$2"; exit 3; }
run()  { if [ "$DRY" -eq 1 ]; then echo "  [dry-run] $*"; else "${SSH[@]}" "$TARGET" "$*"; fi; }
rem()  { "${SSH[@]}" "$TARGET" "$1" 2>/dev/null; }

state_init() {
    mkdir -p "$(dirname "$STATE")"
    [ -f "$STATE" ] || printf '{"host":"%s","started":"%s","gates":{}}\n' "$HOST" "$(date -Is)" > "$STATE"
}
state_set() { # gate status evidence
    python3 - "$STATE" "$1" "$2" "$3" <<'PY'
import json,sys,datetime
p,g,s,e=sys.argv[1:5]
d=json.load(open(p))
d.setdefault("gates",{})[g]={"status":s,"at":datetime.datetime.now().isoformat(timespec="seconds"),"evidence":e}
json.dump(d,open(p,"w"),indent=2)
PY
}
gate_done() { python3 - "$STATE" "$1" <<'PY'
import json,sys
d=json.load(open(sys.argv[1])); sys.exit(0 if d.get("gates",{}).get(sys.argv[2],{}).get("status")=="ok" else 1)
PY
}
skip_if_done() {
    if [ "$RESUME" -eq 1 ] && gate_done "$1"; then
        echo "  (Gate $1 bereits ok — uebersprungen, Vorpruefung laeuft trotzdem)"
        return 0
    fi
    return 1
}

state_init
echo "q2-downgrade  host=$TARGET  dry_run=$DRY  flash_mcus=$FLASH  state=$STATE"

# ------------------------------------------------------------------ Gate 1
GATE=1
if ! skip_if_done 1; then
    step 1 "Erreichbarkeit und Zugang"
    if [ "$DRY" -eq 0 ]; then
        "${SSH[@]}" "$TARGET" 'echo ROOT_OK $(id -u)' >/dev/null 2>&1 || true
        root_ok=$("${SSH[@]}" "root@${HOST}" 'id -u' 2>/dev/null)
        [ "$root_ok" = "0" ] || fail 1 "root-ssh-fehlt"
        ok "root@$HOST"
    fi
    home=$(rem 'echo $HOME'); [ "$home" = "/home/mks" ] || say "Warnung: mks-Home ist $home"
    state_set 1 ok "root+$USER_"
fi

# ------------------------------------------------------------------ Gate 2
GATE=2
if ! skip_if_done 2; then
    step 2 "Iststand und Sicherung"
    pkg=$(rem 'dpkg-query -W -f="${db:Status-Abbrev}${Package}=${Version}" qidi-q2-system 2>/dev/null')
    src=$(rem 'dpkg-query -W -f="${db:Status-Abbrev}${Package}=${Version}" qd-q2-system 2>/dev/null')
    say "Paket" "${pkg:-<keins>}"; say "Quellpaket" "${src:-<keins>}"
    free=$(rem 'df -BG --output=avail / | tail -1 | tr -dc 0-9')
    say "Platz frei" "${free} GiB"
    [ "${free:-0}" -ge 6 ] || fail 2 "zu-wenig-platz"
    if [ "$DRY" -eq 0 ]; then
        "${SSH[@]}" "root@${HOST}" 'B=/root/q2-backup-$(date +%Y%m%d); mkdir -p $B; \
          [ -f $B/printer_data.tar.gz ] || tar czf $B/printer_data.tar.gz -C /home/qidi printer_data 2>/dev/null; \
          [ -f $B/etc-critical.tar.gz ] || tar czf $B/etc-critical.tar.gz -C / etc/systemd/system etc/wpa_supplicant etc/network etc/fstab etc/hostname etc/hosts 2>/dev/null; \
          [ -f $B/ssh-hostkeys.tar.gz ] || tar czpf $B/ssh-hostkeys.tar.gz -C / etc/ssh/ssh_host_* 2>/dev/null; \
          dpkg-query -W -f="\${db:Status-Abbrev}\${Package}=\${Version}\n" > $B/dpkg.txt 2>/dev/null; \
          sha256sum $B/* ' || fail 2 "sicherung-fehlgeschlagen"
        fstab_sum=$("${SSH[@]}" "root@${HOST}" 'sha256sum /etc/fstab' | cut -d' ' -f1)
        hk_sum=$("${SSH[@]}" "root@${HOST}" 'sha256sum /etc/ssh/ssh_host_* | sha256sum' | cut -d' ' -f1)
        state_set 2 ok "fstab=$fstab_sum hostkeys=$hk_sum"
        echo "  Referenz gespeichert: fstab=$fstab_sum hostkeys=$hk_sum"
    else
        echo "  [dry-run] Sicherung nach /root/q2-backup-<datum>/"
    fi
fi

# ------------------------------------------------------------------ Gate 3
GATE=3
if ! skip_if_done 3; then
    step 3 "Dienste stoppen, Heim umstellen"
    run 'systemctl stop klipper moonraker crowsnest algo_app qidi-tuning qidi-client' >/dev/null
    link=$(rem 'readlink /home/mks')
    if [ "$link" = "/home/qidi" ]; then
        run 'unlink /home/mks && install -d -m 0755 -o mks -g netdev /home/mks' || fail 3 "heim-umstellung"
    fi
    if [ "$DRY" -eq 0 ]; then
        [ -z "$(rem 'readlink /home/mks')" ] || fail 3 "mks-ist-weiter-symlink"
        ok "/home/mks echtes Verzeichnis"
    fi
    state_set 3 ok "mks-real"
fi

# ------------------------------------------------------------------ Gate 4
GATE=4
if ! skip_if_done 4; then
    step 4 "Paketwechsel 01.01.02.04 -> 1.1.1"
    deb_sum=$(rem "sha256sum $DEB 2>/dev/null" | cut -d' ' -f1)
    [ "$deb_sum" = "fcb48d77cbf707079cee2ecc00913f539d80d2221e16935592738c449e6eb700" ] \
        || fail 4 "deb-fehlt-oder-falscher-hash($deb_sum)"
    ok ".deb hashgleich"
    if [ "$DRY" -eq 0 ]; then
        out=$("${SSH[@]}" "root@${HOST}" "cp -a /etc/fstab /root/q2-fstab.keep; \
          dpkg --remove qd-q2-system >/tmp/g4.log 2>&1; r1=\$?; \
          [ -f /etc/fstab ] || cp -a /root/q2-fstab.keep /etc/fstab; \
          DEBIAN_FRONTEND=noninteractive dpkg -i $DEB >>/tmp/g4.log 2>&1; r2=\$?; \
          echo G4 remove=\$r1 install=\$r2; \
          dpkg-query -W -f='\${db:Status-Abbrev}\${Package}=\${Version}\n' qid-q2-system qidi-q2-system 2>/dev/null")
        echo "$out" | sed 's/^/  /'
        echo "$out" | grep -q 'remove=0 install=0' || fail 4 "dpkg-fehler (siehe /tmp/g4.log)"
        now=$("${SSH[@]}" "root@${HOST}" 'sha256sum /etc/fstab' | cut -d' ' -f1)
        want=$(python3 -c "import json;print(json.load(open('$STATE'))['gates']['2']['evidence'].split('fstab=')[1].split()[0])")
        [ "$now" = "$want" ] || fail 4 "fstab-nachher-abweichend"
        ok "fstab hashgleich"
    fi
    state_set 4 ok "1.1.1-installiert"
fi

# ------------------------------------------------------------------ Gate 5
GATE=5
if ! skip_if_done 5; then
    step 5 "Werkskomplement, Units, Env, Rechte"
    [ -n "$COMP" ] && [ -d "$COMP" ] || fail 5 "komplement-pfad-fehlt(--complement)"
    if [ "$DRY" -eq 0 ]; then
        # pfadgenau: keine Elternverzeichnisse ueberschreiben
        for sub in ./home/mks/klippy-env ./home/mks/moonraker-env ./home/mks/crowsnest; do
            tar cf - -C "$COMP" "$sub" | "${SSH[@]}" "root@${HOST}" 'tar xf - -C / --no-overwrite-dir' || fail 5 "venv-$sub"
        done
        tar cf - -C "$COMP" ./usr/local/bin ./root/QIDILink-client | "${SSH[@]}" "root@${HOST}" 'tar xf - -C / --no-overwrite-dir' || fail 5 "binaries"
        refs="$REPO/references"
        tar cf - -C "$refs" units env | "${SSH[@]}" "root@${HOST}" 'mkdir -p /root/q2-complement && tar xf - -C /root/q2-complement' || fail 5 "refs-upload"
        "${SSH[@]}" "root@${HOST}" 'chown -R mks:netdev /home/mks; \
          chown root:root /usr/local/bin/klipper_mcu /usr/local/bin/crowsnest 2>/dev/null; chmod 755 /usr/local/bin/klipper_mcu; \
          chmod 755 /home/mks/crowsnest/crowsnest; \
          for u in klipper moonraker crowsnest klipper-mcu makerbase-client; do \
            install -m 644 -o root -g root /root/q2-complement/units/$u.service /etc/systemd/system/$u.service; done; \
          install -d -m 755 -o mks -g netdev /home/mks/printer_data/systemd; \
          for e in klipper moonraker crowsnest; do install -m 644 -o mks -g netdev /root/q2-complement/env/$e.env /home/mks/printer_data/systemd/$e.env; done; \
          printf "mks ALL=(ALL:ALL) ALL\n" > /etc/sudoers.d/010-mks; chmod 440 /etc/sudoers.d/010-mks; visudo -c' \
          || fail 5 "rechte-units"
        "${SSH[@]}" "root@${HOST}" 'timeout 40 bash /root/q2-complement/mcu-id.sh; systemctl daemon-reload; \
          systemctl enable moonraker crowsnest klipper-mcu makerbase-client; systemctl disable klipper.service' >/dev/null || fail 5 "dienste"
        "${SSH[@]}" "root@${HOST}" '/home/mks/klippy-env/bin/python -c "import serial,greenlet"; /home/mks/moonraker-env/bin/python -c "import tornado,jinja2"' \
          || fail 5 "venv-imports"
        ok "Komplement + Units + Env + Rechte"
    fi
    state_set 5 ok "komplement"
fi

# ------------------------------------------------------------------ Gate 6
GATE=6
if [ "$FLASH" -eq 1 ]; then
    if ! skip_if_done 6; then
        step 6 "MCU-Firmware (Mainboard 1.0.4, Toolhead 1.0.5)"
        if [ "$DRY" -eq 0 ]; then
            "${SSH[@]}" "root@${HOST}" 'cd /tmp; rm -f dict.json; /home/mks/serial_com_dict /dev/ttyS4 >/dev/null 2>&1; /home/mks/zlib_decompress >/dev/null 2>&1; python3 -c "import json;print(\"THR_VOR=\",json.load(open(\"/tmp/dict.json\")).get(\"version\"))"' | tee /tmp/q2-g6a.log
            grep -q 'THR_VOR= None' /tmp/q2-g6a.log && fail 6 "thr-dictionary-leer"
            "${SSH[@]}" "root@${HOST}" 'cd /home/mks && timeout 180 bash mcu_update_THR.sh >/tmp/thr_flash.log 2>&1; echo FLASH_RC=$?; sleep 8; cd /tmp; rm -f dict.json; /home/mks/serial_com_dict /dev/ttyS4 >/dev/null 2>&1; /home/mks/zlib_decompress >/dev/null 2>&1; python3 -c "import json;print(\"THR_NACH=\",json.load(open(\"/tmp/dict.json\")).get(\"version\"))"' | tee /tmp/q2-g6b.log
            grep -q 'FLASH_RC=0' /tmp/q2-g6b.log && grep -q 'KLP_MCU_THR_V2_1.0.5' /tmp/q2-g6b.log || fail 6 "thr-flash-unbestaetigt"
            ok "Toolhead KLP_MCU_THR_V2_1.0.5"
            "${SSH[@]}" "root@${HOST}" 'cd /home/mks && timeout 200 bash mcu_update.sh >/tmp/main_flash.log 2>&1; echo FLASH_RC=$?; sleep 12; m=$(ls /dev/serial/by-id/*QIDI_MAIN* | head -1); cd /tmp; rm -f dict.json; /home/mks/serial_com_dict "$m" >/dev/null 2>&1; /home/mks/zlib_decompress >/dev/null 2>&1; python3 -c "import json;print(\"MAIN_NACH=\",json.load(open(\"/tmp/dict.json\")).get(\"version\"))"; timeout 40 bash /root/q2-complement/mcu-id.sh' | tee /tmp/q2-g6c.log
            grep -q 'KLP_MCU_MAIN_V2_1.0.4' /tmp/q2-g6c.log || fail 6 "main-flash-unbestaetigt"
            ok "Mainboard KLP_MCU_MAIN_V2_1.0.4"
        fi
        state_set 6 ok "mcus-geflasht"
    fi
else
    echo -e "\n== Gate 6 uebersprungen (--flash-mcus nicht gesetzt) =="
fi

# ------------------------------------------------------------------ Gate 7
GATE=7
if ! skip_if_done 7; then
    step 7 "Stack starten"
    run 'systemctl enable klipper.service; systemctl reset-failed klipper; systemctl start klipper-mcu; sleep 2; systemctl start klipper' >/dev/null
    if [ "$DRY" -eq 0 ]; then
        for i in $(seq 1 12); do
            st=$(rem 'curl -s --max-time 6 http://127.0.0.1:7125/printer/info' | python3 -c 'import sys,json;print(json.load(sys.stdin).get("result",{}).get("state",""))' 2>/dev/null)
            [ "$st" = "ready" ] && break
            sleep 5
        done
        [ "$st" = "ready" ] || fail 7 "klipper-nicht-ready($st)"
        ok "klipper ready"
        rem 'grep -aE "Loaded MCU" /home/mks/printer_data/logs/klippy.log | tail -3' | sed 's/^/  /'
    fi
    state_set 7 ok "ready"
fi

# ------------------------------------------------------------------ Gate 8
GATE=8
if ! skip_if_done 8; then
    step 8 "Neustart und Abnahme"
    if [ "$DRY" -eq 0 ]; then
        before=$("${SSH[@]}" "root@${HOST}" 'cat /proc/sys/kernel/random/boot_id')
        "${SSH[@]}" "root@${HOST}" 'sync; systemctl reboot' >/dev/null 2>&1 || true
        sleep 45
        for i in $(seq 1 15); do
            "${SSH[@]}" "root@${HOST}" 'true' >/dev/null 2>&1 && break; sleep 6
        done
        after=$("${SSH[@]}" "root@${HOST}" 'cat /proc/sys/kernel/random/boot_id')
        [ "$before" != "$after" ] || fail 8 "boot-id-unveraendert"
        ok "neue Boot-ID $after"

        chk() { "${SSH[@]}" "root@${HOST}" "$1" 2>/dev/null; }
        [ "$(chk 'dpkg-query -W -f="${db:Status-Abbrev}" qidi-q2-system')" = "ii" ] || fail 8 "paket"
        want=$(python3 -c "import json;print(json.load(open('$STATE'))['gates']['2']['evidence'].split('fstab=')[1].split()[0])")
        [ "$(chk 'sha256sum /etc/fstab' | cut -d' ' -f1)" = "$want" ] || fail 8 "fstab"
        [ "$(chk 'systemctl is-enabled ssh')" = "enabled" ] || fail 8 "ssh-disabled"
        [ "$(chk 'curl -s --max-time 8 http://127.0.0.1:7125/printer/info' | grep -c '"ready"')" -ge 1 ] || fail 8 "klipper-nicht-ready"
        for o in mcu 'mcu%20THR' 'mcu%20mcu_box1'; do
            chk "curl -s --max-time 8 'http://127.0.0.1:7125/printer/objects/query?$o'" | sed 's/^/  /'
        done
        ok "Abnahme"
    fi
    state_set 8 ok "abgenommen"
fi

echo
echo "Q2_DOWNGRADE status=ok host=$HOST gates_bis=8 state=$STATE"
[ "$FLASH" -eq 0 ] && echo "Hinweis: MCU-Firmware wurde nicht angefasst (--flash-mcus)."
exit 0

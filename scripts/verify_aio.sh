#!/bin/bash
# Read-only acceptance check for the Superuser AIO (BunnyBox + HelixScreen) on Q2 1.1.1
set +e
C=/home/mks/printer_data/config
echo "== aio state =="
ls -l /home/mks/.aio* /home/mks/printer_data/config/.aio* 2>/dev/null
cat /home/mks/printer_data/config/aoi.ini /home/mks/aoi.ini 2>/dev/null | head -12
echo "== snapshots =="
ls -ld /home/mks/mudstockbackups 2>/dev/null && find /home/mks/mudstockbackups -maxdepth 1 -mindepth 1 -printf '%f\n' 2>/dev/null | head -5
echo "== services =="
for u in klipper moonraker crowsnest helixscreen helle-screen; do printf '%-16s %-9s %s\n' "$u" "$(systemctl is-enabled $u.service 2>&1|head -1)" "$(systemctl is-active $u.service 2>&1|head -1)"; done
echo "== helixscreen =="
ls -ld /home/mks/helixscreen 2>/dev/null; ls -l /home/mks/helixscreen/config/settings.json 2>/dev/null
systemctl list-units --all --no-legend 2>/dev/null | grep -i helix | head -3
echo "== happy hare =="
ls -ld /home/mks/Happy-Hare 2>/dev/null
for p in /home/mks/klipper/klippy/extras/mmu.py /home/mks/klipper/klippy/extras/mmu_machine.py /home/mks/moonraker/moonraker/components/mmu_server.py; do printf '%-58s %s\n' "$p" "$([[ -e $p ]] && echo da || echo fehlt)"; done
echo "== config-includes =="
grep -nE 'include|mmu|happy|helix' $C/printer.cfg 2>/dev/null | head -20
ls $C | grep -iE 'mmu|bunny|happy|helix' | head -10
echo "== klipper/moonraker zustand =="
curl -s --max-time 6 http://127.0.0.1:7125/printer/info | python3 -c 'import sys,json;d=json.load(sys.stdin).get("result",{});print(" state=",d.get("state"))' 2>/dev/null
curl -s --max-time 6 'http://127.0.0.1:7125/printer/objects/list' | tr ',' '\n' | grep -iE 'mmu|box|helix' | head -8
echo "== dateizahl/platz =="
find /home/mks -maxdepth 1 -mindepth 1 -type d -printf '%f\n' 2>/dev/null | sort | head -20
df -h / | tail -1

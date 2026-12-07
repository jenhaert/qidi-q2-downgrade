# AGENT-RUNBOOK — QIDI Q2: 01.01.02.04 → 1.1.1

Diese Datei ist für einen ausführenden Agenten geschrieben. Sie ersetzt Nachdenken über den Ablauf, nicht Prüfen des Iststands. Jeder Schritt endet mit einem **Gate**: einer Zeile, die du prüfst, bevor du weitergehst. Ein Gate, das nicht `ok` meldet, beendet den Lauf.

**Zielzustand:** `qidi-q2-system` = `ii 1.1.1`, `/home/mks` echtes Verzeichnis, Klipper `ready` mit `KLP_MCU_MAIN_V2_1.0.4` und `KLP_MCU_THR_V2_1.0.5`.
**Beweislage:** `DOWNGRADE-STATUS.md` (Gerätelauf) — dort stehen Hashes und Wortlaute; hier stehen nur Handlungen.

## Werkzeug davor (optional, rein lesend)

`q2m` liefert den Iststand und den Plan, bevor du schreibst — siehe [`docs/TOOL-USAGE.md`](docs/TOOL-USAGE.md). Ohne laufenden SSH-Control-Master endet `q2m doctor` mit Exit 1 und `q2m detect` mit Exit 2. `q2m run`/`finalize`/`restore` enden in diesem Build immer mit Exit 3 (gesperrt); sie ersetzen keinen Schritt dieses Runbooks.

## Grenzen (gelten in jedem Schritt)

- Schreibende Schritte ab Gate 3 nur mit ausdrücklicher Freigabe der Bedienperson (`APPROVED=1` in der Umgebung). Ohne Freigabe endet der Lauf nach Gate 2.
- Das Gerät ist ein Produktionsdrucker: kein Zwei-Fronten-Versuch, kein zweiter Neustart, keine MCU-Schreibvorgänge ohne vorher gelesene Ist-Version.
- Ein Zustand, den du nicht messen kannst, ist ein Halt. Rate nie einen Iststand.
- Alle Pfade in Kommandos sind absolut. Führe sie über `ssh root@<PRINTER_IP>` aus, sofern nicht anders vermerkt.

## Zustandsdatei (Wiederaufnahme)

Lege zu Beginn `state/run.json` auf dem **Host** an:

```json
{"printer_ip": "<PRINTER_IP>", "started": "<ISO8601>", "gates": {}}
```

Nach jedem bestandenen Gate: `gates["<n>"] = {"status": "ok", "at": "<ISO8601>", "evidence": "<Kommando oder Hash>"}`.
Bei Wiederaufnahme: lies die Datei, überspringe Gates mit `status=ok`, beginne beim ersten offenen Gate **mit dessen Vorprüfung**, nicht mit dessen Wirkung.

## Gate 0 — Artefakte vollständig und hashgleich

```bash
./scripts/preflight-artifacts.sh /pfad/zum/factory-complement
```

Prüft jede Datei aus [`docs/PREREQUISITES.md`](docs/PREREQUISITES.md) gegen ihren SHA-256 und endet mit `GATE0 status=fail` (Exit 1), sobald etwas fehlt.

**Gate:** `GATE0 status=ok`. Erst danach Gate 1.

## Gate 1 — Erreichbarkeit und Zugang

```bash
ssh -o BatchMode=yes root@<PRINTER_IP> 'echo ROOT_OK $(id -u)'
ssh -o BatchMode=yes mks@<PRINTER_IP> 'echo MKS_OK $HOME'
```

**Gate:** beide Zeilen erscheinen, `id -u` = `0`, `$HOME` = `/home/mks`. Fehlt root, hol dir die Freigabe der Bedienperson für den privilegierten Weg; arbeite nicht mit geratenen Passwörtern.

## Gate 2 — Iststand und Sicherung

```bash
ssh root@<PRINTER_IP> 'dpkg-query -W -f="${db:Status-Abbrev}${Package}=${Version}\n" qd-q2-system qidi-q2-system; \
  ls -ld /home/mks /home/qidi; df -h / | tail -1; \
  sha256sum /etc/fstab /etc/ssh/ssh_host_* ; systemctl is-enabled ssh'
```

Erwartet für den Ausgangszustand: `ii qd-q2-system=01.01.02.04`, `un qidi-q2-system=`, `/home/mks -> /home/qidi`, ≥ 6 GB frei.

Sichere **auf dem Gerät und auf dem Host**, vergleiche die Hashes beidseitig:

```bash
ssh root@<PRINTER_IP> 'B=/root/q2-backup-$(date +%Y%m%d); mkdir -p $B; \
  tar czf $B/printer_data.tar.gz -C /home/qidi printer_data; \
  tar czf $B/etc-critical.tar.gz -C / etc/systemd/system etc/wpa_supplicant etc/network etc/fstab etc/hostname etc/hosts; \
  tar czpf $B/ssh-hostkeys.tar.gz -C / etc/ssh/ssh_host_*; \
  dpkg-query -W -f="\${db:Status-Abbrev}\${Package}=\${Version}\n" > $B/dpkg.txt; sha256sum $B/*'
```

**Gate:** drei Archive vorhanden, `sha256sum` auf beiden Seiten identisch, `dpkg.txt` nicht leer. Notiere den Hash von `/etc/fstab` und der Hostkeys in `state/run.json` — beide sind später Vergleichswerte.

## Gate 3 — Dienste stoppen und Heim umstellen

```bash
ssh root@<PRINTER_IP> 'systemctl stop klipper moonraker crowsnest algo_app qidi-tuning qidi-client; \
  unlink /home/mks; install -d -m 0755 -o mks -g netdev /home/mks; \
  ls -ld /home/mks; getent passwd mks'
```

**Gate:** `/home/mks` ist `directory mks:netdev`, `getent passwd mks` endet auf `/home/mks`, keine Unit der gestoppten Dienste ist `active`.

## Gate 4 — Quellpaket entfernen, 1.1.1 installieren

`/etc/fstab` gehört `qd-q2-system` und ist keine conffile: die Entfernung löscht sie. Rette sie vorher und spiele sie danach zurück.

```bash
# Paket muss auf dem Geraet liegen und hashgleich sein, sonst zuerst hochladen:
sha256sum /root/QD_Q2_SOC_V1.1.1_20260109_Release
#   erwartet fcb48d77cbf707079cee2ecc00913f539d80d2221e16935592738c449e6eb700
#   fehlt sie:  scp QD_Q2_SOC_V1.1.1_20260109_Release root@<PRINTER_IP>:/root/
ssh root@<PRINTER_IP> 'cp -a /etc/fstab /root/q2-fstab.keep; \
  dpkg --remove qd-q2-system; rc1=$?; \
  [ -f /etc/fstab ] || cp -a /root/q2-fstab.keep /etc/fstab; \
  sha256sum /etc/fstab; \
  DEBIAN_FRONTEND=noninteractive dpkg -i /root/QD_Q2_SOC_V1.1.1_20260109_Release; rc2=$?; \
  echo "GATE4 remove=$rc1 install=$rc2"; \
  dpkg-query -W -f="${db:Status-Abbrev}${Package}=${Version}\n" qd-q2-system qidi-q2-system'
```

Erwartet: `GATE4 remove=0 install=0`, danach `ii qidi-q2-system=1.1.1` und keine Zeile für `qd-q2-system`.

**Gate:** Rückgabewerte beide `0`, Paketstand wie erwartet, `/etc/fstab`-Hash identisch zum Wert aus Gate 2, Hostkey-Hashes unverändert. Weicht ein Hash ab, halte an und melde den Vergleich.

## Gate 5 — Werkskomplement einspielen

Das Paket bringt keine Venvs, keine Legacy-Units, keine Env-Dateien, keine Werks-LMDB. Ohne diesen Schritt hat das Gerät kein Klipper.

**Zwei Hälften, zwei Gates.** Hälfte 1 = Venvs und Binaries (5a), Hälfte 2 = Units, Env, Werksdaten (5b). Bricht Hälfte 2 ab, wiederhole nur sie; bricht Hälfte 1 ab, installiere zuerst das `.deb` erneut (`dpkg -i`), dann Hälfte 1 erneut — ein Teilbaum ohne Units ist kein Zwischenstand, den du weiterverwenden kannst.


**Entpacke pfadgenau.** Ein `tar x -C /` über Archive mit `.`/`./home`/`./usr`/`./root`-Einträgen schreibt den Besitzer von `/`, `/root`, `/home`, `/usr/local/bin` um; danach verweigert `sshd` root-Logins.

```bash
# auf dem Host, Quelle: Referenzbundle (test-environment/.cache/migration-bundle/factory-complement)
tar cf - -C "$BUNDLE/factory-complement" ./home/mks/klippy-env ./home/mks/moonraker-env ./home/mks/crowsnest \
  | ssh root@<PRINTER_IP> 'tar xf - -C / --no-overwrite-dir'
tar cf - -C "$BUNDLE/factory-complement" ./usr/local/bin ./root/QIDILink-client \
  | ssh root@<PRINTER_IP> 'tar xf - -C / --no-overwrite-dir'
```

Danach Rechte, Units, Env, Werksdaten:

```bash
ssh root@<PRINTER_IP> 'chown -R mks:netdev /home/mks; \
  chown root:root /usr/local/bin/klipper_mcu /usr/local/bin/crowsnest; chmod 755 /usr/local/bin/klipper_mcu; \
  chmod 755 /home/mks/crowsnest/crowsnest; \
  for u in klipper moonraker crowsnest klipper-mcu makerbase-client; do \
    install -m 644 -o root -g root /root/q2-complement/units/$u.service /etc/systemd/system/$u.service; done; \
  install -d -m 755 -o mks -g netdev /home/mks/printer_data/systemd; \
  for e in klipper moonraker crowsnest; do install -m 644 -o mks -g netdev /root/q2-complement/env/$e.env /home/mks/printer_data/systemd/$e.env; done; \
  install -m 644 -o mks -g netdev /root/q2-complement/database/data.mdb /home/mks/printer_data/database/; \
  install -m 644 -o mks -g netdev /root/q2-complement/database/lock.mdb /home/mks/printer_data/database/; \
  printf "mks ALL=(ALL:ALL) ALL\n" > /etc/sudoers.d/010-mks; chmod 440 /etc/sudoers.d/010-mks; visudo -c; \
  timeout 40 bash /root/q2-complement/mcu-id.sh; cat /home/mks/printer_data/config/MCU_ID.cfg'
```

**Gate:** `visudo -c` endet mit `parsed OK`; `MCU_ID.cfg` enthält eine `serial:`-Zeile mit `usb-Klipper_QIDI_MAIN_`; `find /home/mks -maxdepth 1 -type d` zeigt `klippy-env`, `moonraker-env`, `crowsnest`; `stat -c '%U %a' /usr/local/bin/klipper_mcu` = `root 755`; `python3 -c` in beiden Venvs importiert (`/home/mks/klippy-env/bin/python -c 'import ctypes,serial,greenlet'`, `/home/mks/moonraker-env/bin/python -c 'import tornado,jinja2'`).

Units aktivieren, Klipper dabei **aus** lassen:

```bash
ssh root@<PRINTER_IP> 'systemctl daemon-reload; \
  systemctl enable moonraker crowsnest klipper-mcu makerbase-client; \
  systemctl disable klipper.service; systemctl is-active klipper'
```

**Gate:** die vier Units `enabled`, `klipper` `inactive`.

## Gate 6 — MCU-Firmware (eigener Freigabeschritt)

Ziel: Mainboard `1.0.4`, Toolhead `1.0.5`. Die Box bleibt bei V2 mit `1.1.3` unangetastet.
Zielbinaries prüfen: `/home/mks/klipper.bin` = `eac766ba…9df70`, `/home/mks/klipper_THR.bin` = `e114de22…c8f8b`.

Ist-Versionen **vor** jedem Schreibvorgang lesen, danach erneut:

```bash
ssh root@<PRINTER_IP> 'cd /tmp; rm -f dict.json; \
  /home/mks/serial_com_dict /dev/ttyS4 >/dev/null 2>&1; /home/mks/zlib_decompress >/dev/null 2>&1; \
  python3 -c "import json;print(\"THR_VORHER=\",json.load(open(\"/tmp/dict.json\")).get(\"version\"))"'
```

**Gate 6a:** `THR_VORHER` meldet eine Version (nicht `None`), Dictionary wurde also zuverlässig geliefert. Erst dann:

```bash
ssh root@<PRINTER_IP> 'cd /home/mks && timeout 180 bash /home/mks/mcu_update_THR.sh >/tmp/thr_flash.log 2>&1; echo FLASH_RC=$?; \
  sleep 8; cd /tmp; rm -f dict.json; /home/mks/serial_com_dict /dev/ttyS4 >/dev/null 2>&1; /home/mks/zlib_decompress >/dev/null 2>&1; \
  python3 -c "import json;print(\"THR_NACHHER=\",json.load(open(\"/tmp/dict.json\")).get(\"version\"))"'
```

**Gate 6b:** `FLASH_RC=0` **und** `THR_NACHHER = KLP_MCU_THR_V2_1.0.5`. Weicht die Version ab, ist der Flash nicht bestätigt: halte an, wiederhole ihn nicht blind.

```bash
ssh root@<PRINTER_IP> 'cd /home/mks && timeout 200 bash /home/mks/mcu_update.sh >/tmp/main_flash.log 2>&1; echo FLASH_RC=$?; sleep 12; \
  ls /dev/serial/by-id/ | grep QIDI_MAIN; \
  m=$(ls /dev/serial/by-id/*QIDI_MAIN* | head -1); cd /tmp; rm -f dict.json; \
  /home/mks/serial_com_dict "$m" >/dev/null 2>&1; /home/mks/zlib_decompress >/dev/null 2>&1; \
  python3 -c "import json;print(\"MAIN_NACHHER=\",json.load(open(\"/tmp/dict.json\")).get(\"version\"))"; \
  timeout 40 bash /root/q2-complement/mcu-id.sh; cat /home/mks/printer_data/config/MCU_ID.cfg'
```

**Gate 6c:** `FLASH_RC=0`, `MAIN_NACHHER = KLP_MCU_MAIN_V2_1.0.4`, der `by-id`-Name enthält `MAIN_V2_1.0.4`, und `MCU_ID.cfg` zeigt genau diesen Pfad. Der `by-id`-Name enthält die Firmwareversion und ändert sich durch den Flash — löse das Gerät neu auf, statt den alten Pfad weiterzuverwenden.

## Gate 7 — Stack starten (Klipper erst jetzt)

```bash
ssh root@<PRINTER_IP> 'systemctl enable klipper.service; systemctl reset-failed klipper; \
  systemctl start klipper-mcu; sleep 2; systemctl start klipper; sleep 20; \
  systemctl is-active klipper klipper-mcu moonraker; \
  grep -aE "Loaded MCU" /home/mks/printer_data/logs/klippy.log | tail -3; \
  curl -s --max-time 8 http://127.0.0.1:7125/printer/info | head -c 200'
```

**Gate:** `klipper`, `klipper-mcu`, `moonraker` alle `active`; im Log drei `Loaded MCU`-Zeilen mit `KLP_MCU_MAIN_V2_1.0.4`, `KLP_MCU_THR_V2_1.0.5`, `KLP_MCU_MKS_V2_1.1.3`; `printer/info` meldet `state=ready`.

Ein Restart-Loop direkt nach dem Flash (`FileNotFoundError klippy.log`, Exit 255) ist ein Anlaufartefakt: `systemctl reset-failed klipper && systemctl start klipper` setzt ihn zurück, die Unit bleibt unverändert.

## Gate 8 — Neustart und Abnahme

```bash
ssh root@<PRINTER_IP> 'cat /proc/sys/kernel/random/boot_id'   # vorher notieren
ssh root@<PRINTER_IP> 'sync; systemctl reboot'
# 60-90 s warten, dann:
ssh -o BatchMode=yes root@<PRINTER_IP> 'cat /proc/sys/kernel/random/boot_id; uptime -p'
ssh -o BatchMode=yes mks@<PRINTER_IP> 'echo $HOME; pwd'
```

**Gate 8 (vollständig, alle Zeilen):**

| Prüfung | Kommando | Erwartet |
|---|---|---|
| neue Boot-ID | wie oben | verschieden vom Wert vor dem Neustart |
| frischer Login | `ssh mks@… 'echo $HOME'` | `/home/mks` |
| Paket | `dpkg-query -W -f='${db:Status-Abbrev}${Package}=${Version}\n' qidi-q2-system` | `ii qidi-q2-system=1.1.1` |
| fstab | `sha256sum /etc/fstab` | Hash aus Gate 2 |
| Hostkeys | `sha256sum /etc/ssh/ssh_host_*` | Hash aus Gate 2 |
| WLAN | `ip -4 addr show wlan0 | grep inet; cat /etc/wpa_supplicant/wpa_supplicant-wlan0.conf` | gleiche IPv4, gleiches Profil |
| SSH | `systemctl is-enabled ssh` | `enabled` |
| Dienste | `systemctl is-active klipper moonraker klipper-mcu makerbase-client ssh` | alle `active` |
| Drucker | `curl -s http://127.0.0.1:7125/printer/info` | `state=ready` |
| MCUs | `objects/query?mcu`, `?mcu%20THR`, `?mcu%20mcu_box1` | `1.0.4`, `1.0.5`, `V2_1.1.3` |

**Gate:** jede Zeile erfüllt. Erst danach ist der Downgrade abgenommen.

## Rückweg — 01.01.02.04 wiederherstellen

Nur auf Freigabe, nur nach Gate 8 oder bei Halt. Das Paket liegt auf dem Gerät: `/root/q2-return/update/QD_Q2_SOC_01.01.02.04_20260804_Release_NA` (`8602b645…7dc0`).

```bash
ssh root@<PRINTER_IP> 'systemctl stop klipper moonraker crowsnest makerbase-client; \
  dpkg --remove qidi-q2-system; \
  dpkg -i /root/q2-return/update/QD_Q2_SOC_01.01.02.04_20260804_Release_NA; \
  rm -f /home/mks; ln -s /home/qidi /home/mks; \
  systemctl is-enabled ssh makerbase-wlan0 dhcpcd makerbase-mac'
```

**Gate R:** `dpkg` endet mit `0`, `/home/mks -> /home/qidi`, und **alle vier Units melden `enabled`**. Der Rückweg-Zweig des Quell-Postinst schreibt `*.service`-Dateien unter `/etc/systemd/system` per `sed -i` um und ersetzt dabei die `*.wants`-Symlinks durch reguläre Dateien; `ssh` und `makerbase-wlan0` verlieren dadurch ihre Aktivierung. Stelle sie mit `systemctl enable ssh makerbase-wlan0 dhcpcd` wieder her, bevor du neu startest. MCU-Rückweg (Mainboard `02.01.01.09`, Toolhead `02.02.01.08`) erst nach dem Host-Rollback, mit derselben Vorher/Nachher-Lesung wie in Gate 6.

## Fehlerbilder

| Symptom | Ursache | Handlung |
|---|---|---|
| `dpkg: error … conflicting packages` beim Install | Quellpaket noch installiert | Gate 4 in der Reihenfolge entfernen → installieren |
| Klipper fehlt komplett, `klipper.service not found` | Komplement nicht eingespielt | Gate 5 vollständig nachholen |
| root-SSH `Permission denied` nach dem Entpacken | Elternverzeichnisse umgeschrieben | `chown root:root / /home /usr /usr/local /usr/bin /root`, `chmod 700 /root`, `chown -R mks:netdev /home/mks`, `systemctl restart ssh` |
| `crowsnest` stirbt mit `Permission denied` | Binary 0644 | `chmod 755 /home/mks/crowsnest/crowsnest` |
| `crowsnest` schreibt nach `/home/qidi/...` | Logpfad aus dem Altbaum | `log_path` in `crowsnest.conf` auf `/home/mks/…` setzen |
| `apt` 404 auf `perl-base`/`git` | bullseye-Mirror ohne passende Pool-Dateien | Quellen auf `deb.debian.org` umstellen, Backports entfernen, `apt-get update` |
| Moonraker `503 Klippy Host not connected` | Klipper noch im Anlauf | 20 s warten, Gate 7 erneut lesen |

## Was dieses Runbook nicht abdeckt

Superuser-/BunnyBox-/HelixScreen-Installation (eigener interaktiver Installer), Kalibrierung, FilamentHandling und der Mehrfarbdruck. Dafür gilt `DOWNGRADE-STATUS.md` Abschnitt 8 und `scripts/verify_aio.sh` als Abnahmeprüfung.

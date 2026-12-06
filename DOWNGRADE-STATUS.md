# QIDI Q2 — Downgrade 01.01.02.04 → 1.1.1: durchgeführter Stand (2026-12-06)

Gerät: `<user>@<printer-ip>` (WLAN `<SSID>`), Debian 11, Kernel 5.10.160, machine-id `<redacted>`.
Firmwarestand jetzt: **`qidi-q2-system` = `ii 1.1.1`** (Quellpaket `qd-q2-system` entfernt). Produktionsdrucker, kein Labor.

## 1. Ergebnis

| Prüfung | Ergebnis |
|---|---|
| Paketwechsel | `dpkg --remove qd-q2-system` (rc 0) → `dpkg -i QD_Q2_SOC_V1.1.1_20260109_Release` (rc 0) |
| Neustart | Boot-ID `565c13db-d9a7-4613-b9bf-06fb0df7edae` → `f62a6ba9-b47c-4497-bfc7-6d0789907a46` |
| Login nach Neustart | frisch als `mks`, Home `/home/mks` (echtes Verzeichnis, `mks:netdev`), auch root-Key-Login |
| WLAN | Profil unverändert (`ssid="<SSID>"`), IPv4 192.168.1.50/24, Default-Route |
| SSH | `enabled/active`, Hostkeys SHA256-Set hashgleich zum Vorzustand |
| `/etc/fstab` | hashgleich (`<redacted>`) — Wiederherstellung war nötig, s. Abschnitt 4 |
| Klipper | `active`, Moonraker `state=ready`, 0 Restarts nach sauberem Start |
| MCU Mainboard | **KLP_MCU_MAIN_V2_1.0.4** (per USB-Dict gelesen, by-id umbenannt) |
| MCU Toolhead | **KLP_MCU_THR_V2_1.0.5** (per UART-Dict gelesen) |
| MCU Box | KLP_MCU_MKS_V2_1.1.3 — **nicht geflasht** (V2 mit 1.1.3 ist Zielzustand) |
| Box-Sensorik | im Log `WEIGHT----传感器配置成功`, Box-Heizer/Thermik liefern Werte |
| Dienste | `makerbase-wlan0`, `dhcpcd`, `makerbase-mac`, `ssh`, `klipper`, `moonraker`, `klipper-mcu`, `makerbase-client`, `algo_app`, `nginx` aktiv |
| Offen | `crowsnest` (Webcam) rot: Logpfad-Artefakt, nicht druckrelevant; Superuser-AIO noch nicht installiert |

## 2. Was das Paket NICHT mitbringt (zentraler Befund)

`QD_Q2_SOC_V1.1.1_20260109_Release` ist ein **Update-Paket für das Legacy-Layout**, kein vollständiges System. Fehlt nach reinem `dpkg -i`:

- `klippy-env/bin/` (leer) und `moonraker-env/` (gar nicht vorhanden) — beide Venvs
- `klipper.service`, `moonraker.service`, `crowsnest.service`, `klipper-mcu.service`, `makerbase-client.service`, `QIDILink-client.service`
- `printer_data/systemd/{klipper,moonraker,crowsnest}.env`
- Werks-LMDB (`printer_data/database/{data.mdb,lock.mdb}`), `saved_variables.cfg`
- `MCU_ID.cfg` (wird auf dem Gerät erzeugt), `timelapse.cfg`, `crowsnest.conf`

Der **einzige** verifizierte Weg auf dem echten Gerät war daher: Paket + **Werkskomplement** aus dem Referenzbundle `dcb8d81` (test-environment, `q2m/references/factory-complement`, 174 MB) + Units + Env + Werks-DB.

Ohne dieses Komplement bleibt der Drucker ohne Klipper/Moonraker — genau das ist in diesem Lauf passiert und wurde mit dem Komplement behoben.

## 3. Funktionierende Sequenz (am Gerät verifiziert)

```bash
# 0) Sicherung (Gerät + PC)
dpkg-query -W -f='${db:Status-Abbrev}${Package}=${Version}\n' qd-q2-system
sha256sum /etc/fstab /etc/ssh/ssh_host_*
systemctl is-enabled ssh
tar czf /root/q2-backup-<ts>/printer_data.tar.gz -C /home/qidi printer_data
tar czf /root/q2-backup-<ts>/etc-critical.tar.gz -C / etc/systemd/system etc/wpa_supplicant etc/network etc/fstab etc/hostname etc/hosts
tar czpf /root/q2-backup-<ts>/ssh-hostkeys.tar.gz -C / etc/ssh/ssh_host_*

# 1) Dienste stoppen (am Gerät laufen sie, im Labor waren sie inert)
systemctl stop klipper moonraker crowsnest algo_app qidi-tuning qidi-client

# 2) Heim-Symlink → echtes Verzeichnis
unlink /home/mks
install -d -m 0755 -o mks -g netdev /home/mks

# 3) Quellpaket entfernen — ACHTUNG: /etc/fstab gehört dem Paket und verschwindet
cp -a /etc/fstab /root/q2-fstab.keep
dpkg --remove qd-q2-system
[ -f /etc/fstab ] || cp -a /root/q2-fstab.keep /etc/fstab
sha256sum /etc/fstab   # gegen Ausgangswert prüfen

# 4) Legacy-Paket installieren
DEBIAN_FRONTEND=noninteractive dpkg -i /root/QD_Q2_SOC_V1.1.1_20260109_Release

# 5) Werkskomplement einspielen (aus dem Bundle; NICHT mit tar ueber / entpacken, s. Abschnitt 4)
#    nach /home/mks: klippy-env, moonraker-env, crowsnest
#    nach /usr/local/bin: klipper_mcu (755), crowsnest (Symlink)
#    nach /root: QIDILink-client
#    danach: chown -R mks:netdev /home/mks ; chmod 755 /usr/local/bin/klipper_mcu

# 6) Units, Env, Werksdaten
#    units/*.service → /etc/systemd/system/ (644 root:root)
#    env/*.env → /home/mks/printer_data/systemd/ (644 mks:netdev)
#    database/{data.mdb,lock.mdb} + factory-saved_variables.cfg → printer_data/{database,config}/

# 7) sudo für mks (Werkszustand, per sudoers.d statt /etc/sudoers)
printf 'mks ALL=(ALL:ALL) ALL\n' > /etc/sudoers.d/010-mks ; chmod 440 /etc/sudoers.d/010-mks ; visudo -c

# 8) MCU_ID.cfg aus echter Erkennung
bash /root/mcu-id.sh   # schreibt serial:/dev/serial/by-id/usb-Klipper_QIDI_MAIN_*

# 9) Dienste aktivieren (klipper erst NACH bestätigter MCU-Kompatibilität)
systemctl daemon-reload
systemctl enable moonraker crowsnest klipper-mcu makerbase-client
```

## 4. Fallstricke, die Zeit gekostet haben

1. **`tar x -C /` mit `./`-Einträgen setzt Besitzrechte der Elternverzeichnisse.** Das Komplement-Tar enthielt `.`/`./home`/`./usr`/`./root` → danach gehörten `/`, `/root`, `/home`, `/usr/local/bin` dem Benutzer `linaro`. Folge: **root-SSH verweigert** (sshd-StrictModes). Reparatur: `chown root:root / /home /usr /usr/local /usr/local/bin /root`, `chmod 700 /root`, `chown -R mks:netdev /home/mks`, `systemctl restart ssh`. **Lehre: Komplement immer pfadgenau (`--no-overwrite-dir`, ohne Elternverzeichnisse) oder als Dateiliste entpacken.**
2. **`/etc/fstab` gehört `qd-q2-system`** (keine conffile) → `dpkg --remove` löscht sie. Vorher sichern, danach zurückspielen und Hash vergleichen.
3. **`mcu_update_THR.sh` fehlt überall** außer im Werks-Image. Gültige Quelle: `~/QIDI-Q2-Research/mcu_update_THR.sh`, SHA-256 `7280ae5eda76026e120ede44f975c12d939c66947f04f2015492b232b6b953ae`. Nicht im 1.1.1-Paket, nicht im 01.01.02.04/03.04-Paket, nicht im Referenzbundle.
4. **Klipper-Restartloop direkt nach dem Flash** (`FileNotFoundError klippy.log`, Exit 255) ist transient: während des MCU-Flashs verschwinden/erscheinen `/dev/serial/by-id`-Pfade neu. Nach `systemctl reset-failed klipper && systemctl start klipper` läuft es stabil.
5. **`crowsnest` braucht `chmod 755 /home/mks/crowsnest/crowsnest`** (Komplement liefert 644) und scheitert zusätzlich an einem Logpfad unter `/home/qidi/printer_data/logs/`.
6. **Der `sed`-Defekt über `*.wants/`-Symlinks sitzt nur im Rückweg-Zweig** (`qd-q2-system`-Postinst, `NEEDS_MIGRATION=true`), nicht im Vorwärtspfad. Vorwärts bleiben `ssh`/`makerbase-wlan0`-Enablement intakt (verifiziert).

## 5. MCU-Flash (verifiziert)

```bash
# Toolhead (UART /dev/ttyS4), Klipper gestoppt
#   lesend vorab: serial_com_dict /dev/ttyS4 ; zlib_decompress ; json_reader dict.json
bash /home/mks/mcu_update_THR.sh            # → "Finish", rc 0
#   Bestätigung: serial_com_dict erneut lesen → version = KLP_MCU_THR_V2_1.0.5

# Mainboard (USB), Klipper gestoppt
bash /home/mks/mcu_update.sh                # nutzt /home/mks/klipper.bin
#   by-id wechselt auf ..._MAIN_V2_1.0.4_... , danach Dict lesen → KLP_MCU_MAIN_V2_1.0.4
```

Zielbinaries (geprüft): `klipper.bin` = `eac766bab0ba71cff1ec4a09ea51ad4d80bd0f6996466d8818e02412ba90df70` (QD_Q2_MCU 1.1.1), `klipper_THR.bin` = `e114de22c629167381b68eb6e477b2a8dc93ee98fb2fbdb3c828f95a224c8f8b` (QD_Q2_THR 1.1.1).
Rückweg-Binaries für die MCUs (02.01.01.09 / 02.02.01.08) liegen auf dem Gerät unter `/home/qidi/update/` und zusätzlich auf dem PC.

## 6. Rückweg auf 01.01.02.04

Lab-belegt (run.6M1UU3, byte-identisches Manifest): `dpkg --remove qidi-q2-system` → `dpkg -i QD_Q2_SOC_01.01.02.04_20260804_Release_NA` (auf dem Gerät, 242 MB, sha256 `8602b6453faa445fc20324612b3987ce0cfd40528eaaa18212ea440b250f7dc0`)
→ Heim-Layout `/home/mks` → `/home/qidi` wiederherstellen → ein Neustart → `systemctl is-enabled ssh` **prüfen** (Rückweg-Zweig kann die `*.wants`-Symlinks zerstören) und ggf. `systemctl enable ssh makerbase-wlan0 dhcpcd`.
MCU-Rückweg: Mainboard auf 02.01.01.09, Toolhead auf 02.02.01.08 (Binaries vorhanden) — erst nach dem Host-Rollback.

## 7. Artefakte

| Inhalt | Pfad |
|---|---|
| Gerätesicherung vor dem Umbau | `~/q2-device-backup-20261206/` (printer_data, etc-kritisch, Hostkeys, Zustand, Hashes) |
| Sicherung auf dem Gerät | `/root/q2-backup-20261206-pre-1.1.1/` |
| Komplement + Units + Env + DB | `~/QIDI-Q2-Research/Qidi-Q2-Migration/references/` bzw. `test-environment/.cache/migration-bundle/` |
| THR-Flashskript (Original) | `~/QIDI-Q2-Research/mcu_update_THR.sh` (sha256 s. o.) |
| Installer Superuser AIO (RC3.04) | auf dem Gerät: `/home/mks/q2-superuser/aio_menu.sh` |
| Labornachweise | `~/.hermes/cache/scratch/q2-etappe1-arm64/` (`run.Z8SaML`, `run.F0LkNa`, `run.6M1UU3`, `run.QkSBDJ`, `ETAPPE-1-ABSCHLUSSBERICHT.md`) |

## 8. Nächste Schritte

1. **Superuser AIO Option 1** (BunnyBox + HelixScreen) läuft auf dem Gerät: `bash /home/mks/q2-superuser/aio_menu.sh`, Menü 1. Snapshot wurde automatisch gesetzt (`/home/mks/mudstockbackups/install_20261206_221453.log`, `_AIO_STATE`, `~/aio_config_backup`) — Rücksicherung bis zur Abnahme behalten.
   - Erster Lauf: HelixScreen + KAMP installiert, `aoi.ini` geschrieben; **BunnyBox übersprungen**, weil der Upstream-Installer an `apt` scheiterte.
   - Ursache: `mirrors.ustc.edu.cn` ohne `bullseye-backports`-Release (404) und ein inkonsistenter `bullseye-security`-Index (listet `perl-base`/`git` als `+deb11u5`, Pool liefert die Dateien nicht mehr → fünf 404). Debian-bullseye ist in LTS gewandert.
   - Reparatur: `sources.list` auf `deb.debian.org` umgestellt, Backports entfernt, Security-Zeile als Fallback deaktiviert (alte Quellen als `*.bak-<ts>` in `/root/q2-return/`); `git 2.30.2` installiert, perl auf `+deb11u3` mitgezogen.
   - Danach Menü 1 erneut ausführen; der `git`-Schritt ist jetzt ein No-op.
2. Danach Funktionsabnahme: HelixScreen-Dienst/Display, Happy-Hare-Dateien, MMU-Config, Klipper `ready`.
3. Kalibrierung, Laden/Entladen an allen vier Slots, beaufsichtigter Trocknungstest, kleiner Mehrfarbdruck (Handgriffe am Drucker durch den Nutzer).
4. `crowsnest`-Logpfad reparieren (Webcam, unkritisch).
5. **Installationswerkzeug** für genau diesen Downgrade erstellen (Auftrag angelegt) — es muss die Abschnitte 3–5 kapseln, inklusive Fstab-Rettung, Komplement-Entpacken ohne Elternverzeichnis-Überschreibung und MCU-Flash mit Dict-Verifikation.

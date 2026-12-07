# qidi-q2-downgrade

Werkzeug und dokumentierter Nachweis für den Firmware-Downgrade eines **QIDI Q2** von `01.01.02.04` (neues `qidi`-Layout) auf **1.1.1** (Legacy-`mks`-Layout), wie er für BunnyBox, Happy Hare und HelixScreen vorausgesetzt wird.

Der Ablauf wurde am echten Gerät durchgeführt und verifiziert; die Labornachweise (ARM64, QEMU) liegen getrennt vom Gerätevollzug.

**Werkzeug oder Runbook?** `q2m` ist der Analyse- und Planungsteil (Iststand, Firmware-Prüfung, Plan, Notfallweg) und schreibt nichts — siehe [`docs/TOOL-USAGE.md`](docs/TOOL-USAGE.md) für Befehle, echte Exit-Codes und die bewusst gesperrten Pfade. Ausgeführt wird mit dem Runbook.

**Du bist ein Agent und sollst den Downgrade ausführen?** Nimm [`AGENT-RUNBOOK.md`](AGENT-RUNBOOK.md): Gates in Reihenfolge, je Schritt ein prüfbarer Abschluss, Zustandsdatei für die Wiederaufnahme, Halt bei unklarem Iststand. Dieses README erklärt *warum*, das Runbook sagt *was zu tun ist*. Für Fehlerbilder während eines Laufs: die Tabelle am Ende des Runbooks.

## Warum das nicht einfach `dpkg -i` ist

`QD_Q2_SOC_V1.1.1_20260109_Release` ist ein **Update-Paket für das Legacy-Layout**, kein vollständiges System. Nach dem reinen Paketwechsel fehlen:

- `klippy-env/bin/` (leerer Skelettordner) und `moonraker-env/` (gar nicht vorhanden)
- `klipper.service`, `moonraker.service`, `crowsnest.service`, `klipper-mcu.service`, `makerbase-client.service`, `QIDILink-client.service`
- `printer_data/systemd/{klipper,moonraker,crowsnest}.env`
- Werks-LMDB (`printer_data/database/`), `saved_variables.cfg`
- `MCU_ID.cfg` (wird auf dem Gerät erzeugt), `timelapse.cfg`, `crowsnest.conf`

Der Drucker hat danach **kein Klipper**. Diese Lücke füllt das Werkskomplement aus dem Referenzbundle; die Units und Env-Dateien liegen hier unter `references/`, damit sie prüfbar sind.

## Verifizierter Endzustand (echtes Gerät, 2026-12-06)

| Prüfung | Ergebnis |
|---|---|
| Paket | `qidi-q2-system` = `ii 1.1.1`, `qd-q2-system` entfernt |
| Neustart | neue Boot-ID, danach frischer Login als `mks` |
| Heim | `/home/mks` echtes Verzeichnis `mks:netdev`, 9.229 Dateien, keine Links in den Altbaum |
| WLAN / SSH | Profil und Hostkey-Set hashgleich zum Vorzustand, `/etc/fstab` hashgleich |
| Klipper | `active`, Moonraker `state=ready`, 0 Restarts |
| MCUs (per Dictionary gelesen) | `KLP_MCU_MAIN_V2_1.0.4`, `KLP_MCU_THR_V2_1.0.5`, Box `KLP_MCU_MKS_V2_1.1.3` (nicht geflasht) |
| Box-Sensorik | Sensor-Initialisierung im Log erfolgreich, Heizer/Thermik liefern Werte |

## Die sieben Fallstricke, die dieses Repo dokumentiert

1. **`tar x -C /` mit `./`-Einträgen** setzt Besitzrechte der Elternverzeichnisse (`/`, `/root`, `/home`, `/usr/local/bin`) auf den Archivbesitzer — danach verweigert `sshd` root-Logins (StrictModes). Komplement pfadgenau entpacken.
2. **`/etc/fstab` gehört `qd-q2-system`** und ist keine conffile: `dpkg --remove` löscht sie. Vorher sichern, danach zurückspielen, Hash vergleichen.
3. Der **`sed`-Defekt über `*.wants/`-Symlinks** sitzt nur im Rückweg-Zweig (`NEEDS_MIGRATION=true`), nicht im Vorwärtspfad: der Rückweg kann `ssh`/`makerbase-wlan0` deaktivieren — dort nach dem Neustart `systemctl is-enabled` prüfen.
4. **`mcu_update_THR.sh` existiert nur im Werks-Image.** Es ist nicht in den Firmware-Paketen enthalten; hier liegt die verifizierte Kopie unter `vendor/` mit `SHA256SUMS`.
5. Nach einem MCU-Flash **ändert sich der `/dev/serial/by-id`-Name** (er enthält die Firmwareversion) — Gerät neu auflösen und `mcu-id.sh` erneut laufen lassen.
6. Klipper kann direkt nach dem Flash in einen **Restart-Loop** laufen (`klippy.log` fehlt, Exit 255). `systemctl reset-failed klipper && systemctl start klipper` beruhigt das; die Unit ist in Ordnung.
7. Das Komplement liefert `crowsnest/crowsnest` als `0644` — ohne `chmod 755` stirbt die Unit mit `Permission denied`.

## Werkzeuge (alle rein lesend oder ausdrücklich freigegeben)

| Werkzeug | Zweck | Schreibt? |
|---|---|---|
| `scripts/q2-detect.sh --host <IP>` | Entscheider: Layout, Paket, Komplement, MCU-Versionen, apt, WLAN → **eine Empfehlung** (`in-band`, `in-band-komplement-fehlt`, `legacy-reparieren`, `fertig`, `unklar`) | nein |
| `scripts/q2-collect-complement.sh` | sichert auf dem Drucker die sieben Komplement-Pfade als tar + Manifest (vor dem Umbau ausführen!) | nur ein Archiv |
| `scripts/extract-factory-complement.sh --rootfs <img>` | holt die Legacy-Venvs aus dem offiziellen Recovery-Abbild und prüft sie gegen `docs/COMPLEMENT-MANIFEST.sha256` | ins eigene Ausgabeverzeichnis |
| `scripts/preflight-artifacts.sh <komplement>` | Gate 0: prüft jede Datei gegen ihren SHA-256, endet mit Exit 1 sobald etwas fehlt | nein |
| `scripts/q2-downgrade.sh --host <IP> [--dry-run] [--yes] [--flash-mcus]` | das Runbook als Code: acht Gates, `state/run.json`, Wiederaufnahme mit `--resume` | ja, nur mit `--yes` |
| `scripts/verify_aio.sh` | Abnahmeprüfung nach der Superuser-Installation | nein |

Typischer Ablauf für einen Nutzer:

```bash
./scripts/q2-detect.sh --host <PRINTER_IP>                 # was gilt für mein Gerät?
./scripts/q2-collect-complement.sh                         # auf dem Drucker, VOR dem Umbau
./scripts/preflight-artifacts.sh ./factory-complement      # Gate 0
./scripts/q2-downgrade.sh --host <PRINTER_IP> --dry-run    # ansehen
./scripts/q2-downgrade.sh --host <PRINTER_IP> --yes        # ausführen
```

Neben dem Runbook: `docs/CALIBRATION.md` (Handgriffe mit erwarteten Werten) und `docs/AIO-LAYOUT-FIX.md` (der AIO blockiert nach dem Downgrade an einer zurückgebliebenen Altlast — Patch enthalten).

## Aufbau

```
q2m/            Werkzeug (Ist-Stand-Erkennung, Planung, Migration, Wiederaufnahme, Rückweg)
tests/          Unit- und Szenariotests dazu
docs/           Review-Befunde und Grenzen des Werkzeugs
references/     Legacy-Units, Env-Dateien, Sudoers-Vorlage, mcu-id.sh (aus dem Werkskomplement)
vendor/         mcu_update_THR.sh + SHA256SUMS (Original-Werksskript, unverändert)
scripts/        verify_aio.sh — rein lesende Abnahmeprüfung nach der Superuser-Installation
DOWNGRADE-STATUS.md   vollständiger Bericht des Gerätelaufs inkl. Sequenz und Hashes
```

**Nicht enthalten:** die 174 MB Werksbinaries/Venvs des Komplements und die Werks-LMDB. Sie stammen aus dem Hersteller-Image und werden über `references/factory-complement/` (per `.gitignore` ausgeschlossen) bzw. aus dem eigenen Geräteabbild bezogen. Ebenfalls nicht enthalten: Geräte-IP, SSID, `machine-id`, Hostkey-Fingerprints, Schlüsselmaterial.

## Sicherheitsgrenzen

- Der Produktivpfad von `q2m` ist gesperrt (`--ssh --approve run/finalize` endet vor jedem Setup mit Exit 3, solange keine unabhängig qualifizierten MCU- und Paketadapter existieren). Nur `--lab-root`-Läufe sind freigegeben.
- MCU-Schreibvorgänge nur nach vorher gelesener Ist-Version und mit Dictionary-Verifikation danach.
- Vor jedem Schreibvorgang: Sicherung von `printer_data`, `/etc/systemd/system`, `etc/wpa_supplicant`, `etc/network`, `fstab/hostname/hosts`, Hostkeys, `dpkg`-Status — auf Gerät **und** Host, Hashes beidseitig vergleichen.
- Kein Rückweg ohne erneute Enablement-Prüfung nach dem Neustart (Fallstrick 3).

## Herkunft der Dateien

`references/units`, `references/env`, `references/sudoers` und `references/mcu-id.sh` sind Werksinhalte aus dem Q2-Recovery-Image (QIDI). `vendor/mcu_update_THR.sh` ist ein unverändertes Herstellerskript (`sha256 7280ae5e…`) und wird hier nur zur Nachvollziehbarkeit vorgehalten; Rechte an den Originaldateien liegen beim Hersteller. Der übrige Code und die Dokumentation stammen aus dieser Arbeit.

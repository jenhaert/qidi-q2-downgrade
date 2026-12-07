# Vorbedingungen — welche Artefakte, woher, mit welchem Hash

Diese Datei ist Gate 0 des [`AGENT-RUNBOOK.md`](../AGENT-RUNBOOK.md). Sie listet **jede** Datei, die ein Lauf braucht: Name, Herkunft, Zielpfad auf dem Gerät, Größe und SHA-256.

**Es werden keine Fremdbinaries mitgeliefert.** Die Hashes erlauben einem Agenten, lokal beschaffte Dateien zu prüfen, bevor er sie auf ein Gerät schreibt. Fehlt eine Datei oder weicht ein Hash ab, endet der Lauf hier.

## Fundorte (offizielle Quellen, nur Verweise — keine Dateien im Repo)

| Artefakt | Offizieller Fundort |
|---|---|
| `Q2_V1.1.1.zip`, `QD_Q2_01.01.02.04.zip` | <https://github.com/QIDITECH/QIDI_Q2/releases> — Asset `Q2_V1.1.1.zip` bzw. `QD_Q2_01.01.02.04.zip` |
| Direktlink 1.1.1 | <https://github.com/QIDITECH/QIDI_Q2/releases/download/Q2_V1.1.1/Q2_V1.1.1.zip> |
| Werks-Recovery-Abbild `KLP_IMG_QD_Q2_V1.0.1_…img` | QIDI-Wiki, Seite „flash-emmc": <https://wiki.qidi3d.com/en/Memo/flash-emmc> |
| Komplement-Quelle (Venvs, Units, UI-Client) | liegt in ebendiesem Recovery-Abbild bzw. auf einem intakten Gerät — **kein** Download-Angebot Dritter |
| Hintergrund zum eMMC-/USB-Weg | <https://github.com/qidi-community/q2-wiki> (Community-Doku, nur als Lesehilfe) |

Verweise sind Zitat und zulässig; Dateien werden hier nicht gespiegelt. Prüfe bei jedem Download die SHA-256 aus Abschnitt A gegen die Release-Angabe, bevor du sie auf ein Gerät bringst.

## A. Firmware-Pakete (Hersteller-Veröffentlichung)

| Datei | Quelle | Ziel auf dem Gerät | Größe | SHA-256 |
|---|---|---|---|---|
| `Q2_V1.1.1.zip` | QIDITECH/QIDI_Q2, Release `Q2_V1.1.1` | — (wird entpackt) | 137.148.308 | `4c7d0f5b52d1a780f3e02b92bea6c7b751690c2b4da529eafd2ceb662241ecb7` |
| `QD_Q2_SOC_V1.1.1_20260109_Release` | aus obigem ZIP | `/root/QD_Q2_SOC_V1.1.1_20260109_Release` | 137.066.788 | `fcb48d77cbf707079cee2ecc00913f539d80d2221e16935592738c449e6eb700` |
| `QD_Q2_MCU` | aus obigem ZIP | `/home/mks/klipper.bin` (kommt mit dem `.deb`) | 46.740 | `eac766bab0ba71cff1ec4a09ea51ad4d80bd0f6996466d8818e02412ba90df70` |
| `QD_Q2_THR` | aus obigem ZIP | `/home/mks/klipper_THR.bin` (kommt mit dem `.deb`) | 34.780 | `e114de22c629167381b68eb6e477b2a8dc93ee98fb2fbdb3c828f95a224c8f8b` |
| `QD_Q2_SOC_01.01.02.04_20260804_Release_NA` | QIDITECH, Paket 01.01.02.04 | `/root/q2-return/update/` (Rückweg) | 242.784.072 | `8602b6453faa445fc20324612b3987ce0cfd40528eaaa18212ea440b250f7dc0` |
| `QD_Q2_MCU_02.01.01.09_20260303.bin` | 01.01.02.04-Paket | Rückweg Mainboard | 40.388 | `—` (vor Gebrauch selbst messen) |
| `QD_Q2_THR_02.02.01.08_20260303.bin` | 01.01.02.04-Paket | Rückweg Toolhead | 35.056 | `1d34b4b0142f2a2047f08c2fae59d827bcee0adbd1563b4bd1de311dff8b2d62` |

## B. Werkskomplement (nicht im Repo — aus dem Gerät oder dem Recovery-Abbild)

Beim Komplement handelt es sich um Herstellerinhalte (Venvs, Binaries, UI-Client). Es wird **nicht** veröffentlicht, sondern lokal beschafft und über [`COMPLEMENT-MANIFEST.sha256`](COMPLEMENT-MANIFEST.sha256) geprüft: **7.509 Einträge, 164.282.700 Bytes**.

Drei zulässige Quellen, in dieser Reihenfolge:

1. **Sicherung des Geräts vor dem Umbau** (`/root/q2-backup-*/printer_data.tar.gz` enthält nur `printer_data`; die Venvs liegen außerhalb — deshalb zusätzlich `/home/qidi/klippy-env`, `/home/qidi/moonraker-env`, `/usr/local/bin/klipper_mcu`, `/home/qidi/crowsnest` mitsichern, solange das Gerät noch im qidi-Layout läuft).
2. **Werks-Recovery-Abbild** `KLP_IMG_QD_Q2_V1.0.1_20250505_Release.img` (QIDI-Wiki, flash-emmc): darin liegt `/home/mks/{klippy-env,moonraker-env,crowsnest}` sowie `/usr/local/bin/klipper_mcu`. Extrahieren über die Partitionstabelle (`rkaf-parsed.txt`/`parameter.txt` im Abbild-Ordner), nicht über einen blinden Mount des Gesamt-Abbilds.
3. **Ein intaktes 1.1.1-Gerät** desselben Typs, gleiche Auswahl an Pfaden.

Zielstruktur auf dem Gerät (das Runbook kopiert genau diese Pfade):

| Pfad | Typ | Prüfsumme (Referenz) |
|---|---|---|
| `/home/mks/klippy-env/` | Baum, `/bin/python` → `/usr/bin/python3` | siehe Manifest |
| `/home/mks/moonraker-env/` | Baum, `/bin/python` → `/usr/bin/python3` | siehe Manifest |
| `/home/mks/crowsnest/` | Baum, ausführbar `crowsnest` | `crowsnest` = `e8d079252179c695945c7f685d022985c24238436ee1de3d478f572dd94129b8` |
| `/usr/local/bin/klipper_mcu` | Datei, Modus 755 | `7e552374ac1783dd0a917bb553e3b533101a61ff0ebd1c2ddb4fcf3a1394f49a` |
| `/usr/local/bin/crowsnest` | Symlink → `/home/mks/crowsnest/crowsnest` | — (Ziel prüfen) |
| `/root/QIDILink-client/` | Baum | siehe Manifest |
| `database/data.mdb`, `database/lock.mdb` | Werks-LMDB | im Manifest nicht enthalten (nicht beschafft) — Moonraker legt sie sonst neu an |

Prüfen, bevor irgendetwas geschrieben wird:

```bash
# Manifest liegt neben dieser Datei; Pfade sind relativ zum Komplement-Wurzelverzeichnis
cd /pfad/zum/factory-complement
sha256sum --quiet -c /pfad/zu/qidi-q2-downgrade/docs/COMPLEMENT-MANIFEST.sha256 \
  || echo "KOMPLEMENT UNVOLLSTÄNDIG — Lauf beenden"
```

## C. Legacy-Units, Env-Dateien, Sudoers, `mcu-id.sh` (im Repo, prüfbar)

| Datei | SHA-256 |
|---|---|
| `references/units/klipper.service` | `072eb99fdb3f3727390d19788e558a2281524d3998a176aa564bd60c2ecca9f3` |
| `references/units/klipper-mcu.service` | `b86082dbd22b35a1115d688b5723c255cab7a2923fea21f7bd5d7f2098536939` |
| `references/units/moonraker.service` | `799098d30b8a8f1ec4b8c9b781e76706b00c3ab858407fa321892d493a5c22f8` |
| `references/units/crowsnest.service` | `d97be8dde23c0ea61ec9179fc67ddfc7e5164c8b8602f61b3b8b42b73c5b6ce7` |
| `references/units/makerbase-client.service` | `85d99105748b0b4bc5fcfdf1054122f56aa51c9d9ff90c2b42a1bbd41625f365` |
| `references/units/QIDILink-client.service` | `ff1a91872481228ecb675316e6d317428e6002639b6bb508a5e3c5160c2fe6d6` |
| `references/env/klipper.env` | `cc4600b1746903ab99dce0f0929ed1075de3601cb6c97dfcc77ad2b762cd544d` |
| `references/env/moonraker.env` | `659634f5921d81e2ecd7659464a6015dbcfc9c837d4bbe3116b71c5d1301c303` |
| `references/env/crowsnest.env` | `69b13ecb85711c40375839636faf1a714340e5cf7589c8f77665e379381e5023` |
| `references/sudoers` | `5909cfcf4c7052c8e3a97e2555d25e92a6097992d1fcfdc01ef39f96477b3e61` |
| `references/mcu-id.sh` | `402cb60dfdb2090ff8f1513d5c89b64157cc55689d620854fc8fd98a25213cbb` |
| `vendor/mcu_update_THR.sh` | `7280ae5eda76026e120ede44f975c12d939c66947f04f2015492b232b6b953ae` |

## D. Nicht beschaffbar, bewusst nicht Teil des Laufs

- Bootloader-Abbilder der MCUs (werden nie geschrieben; das Runbook fasst sie nicht an).
- Werks-`10-moonraker.pkla` (Polkit) — fehlt bei 01.01.02.04, das Postinst behandelt sie als optional.
- `/lib/udev/rules.d/60-usbmount.rules` — fehlt in dieser Baseline; das Postinst meldet den `sed`-Fehler und läuft weiter.

## Gate 0 (Abschluss dieser Datei)

Ein Lauf darf erst beginnen, wenn **alle** Zeilen aus Abschnitt A und C vorhanden und hashgleich sind und das Komplement aus Abschnitt B gegen sein Manifest geprüft wurde. `scripts/preflight-artifacts.sh` führt genau diese Prüfung aus und endet mit Exit 1, sobald etwas fehlt.

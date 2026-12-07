# q2m — wie man das Werkzeug benutzt (und was es heute nicht tut)

`q2m` ist der **Analyse- und Planungsteil** dieses Repos. Es liest den Druckerzustand, prüft Firmware-Assets und erzeugt einen Migrationsplan. Es **schreibt nicht** auf das Gerät: In diesem Build sind mutierende Operationen deaktiviert, und der Produktivpfad über SSH ist gesperrt.

Für den tatsächlichen Downgrade gilt [`../AGENT-RUNBOOK.md`](../AGENT-RUNBOOK.md). Rollenverteilung:

| Aufgabe | Werkzeug |
|---|---|
| Iststand ermitteln, Plan anzeigen, Firmware-Assets prüfen, Notfallweg nachlesen | `q2m` (dieses Dokument) |
| Downgrade am Gerät ausführen, MCUs flashen, abnehmen | `AGENT-RUNBOOK.md` |

## Voraussetzung: SSH-Master (das Werkzeug fasst keine Zugangsdaten an)

`q2m` öffnet selbst keine Verbindung und liest keine Passwörter. Es benutzt einen bereits authentifizierten Control-Master:

```bash
ssh -M -S ~/.ssh/q2-master.sock -fN mks@<PRINTER_IP>   # einmal, mit deinen Zugangsdaten
ssh -O check -S ~/.ssh/q2-master.sock mks@<PRINTER_IP> # muss "Master running" melden
python3 -m q2m doctor --socket ~/.ssh/q2-master.sock --host <PRINTER_IP>
```

Ohne laufenden Master endet `doctor` mit Exit 1 und `detect` mit Exit 2. Das ist kein Fehler, sondern die Zugangsschranke.

## Befehle, die heute funktionieren

Alle Ausgaben unten sind echt gemessen (`python3 -m q2m <cmd>` in diesem Repo).

| Befehl | Wirkung | Exit |
|---|---|---|
| `q2m doctor` | prüft Umgebung, Firmware-Store, Master | `0` ok, `1` Master/Umgebung fehlt |
| `q2m detect --json` | liest Layout, Pakete, Dienste, MCUs vom Gerät | `0` ok, `2` kein Zugang |
| `q2m firmware list` | zeigt die geprüften Assets mit Rollen, Quelle, SHA-256 | `0` |
| `q2m firmware verify` | prüft die Hashes im Firmware-Store | `0` alle vorhanden, `1` Assets fehlen |
| `q2m plan --dry-run` | Ist/Soll/Entscheidung je Komponente, ohne Live-Erkennung nutzbar | `0` |
| `q2m recovery` | druckt die Notfallwiederherstellung (nur Dokumentation) | `0` |

Beispiel `plan --dry-run` ohne Gerät (fällt bewusst auf die dokumentierte Baseline zurück):

```
WARNING q2m: Live-Erkennung nicht verfügbar (… SSH control master is not running …) — verwende dokumentierte Baseline
Migrationsplan (TROCKENLAUF) — Ist / Soll / Entscheidung je Komponente
[SOC]  Ist : Firmware 01.01.02.04, Layout q2_112, Heimverzeichnis /home/qidi
       Soll: legacy_mks-Struktur auf 1.1.1: echtes /home/mks, Nutzer mks:netdev …
```

## Befehle, die absichtlich verweigern (Exit 3)

```bash
python3 -m q2m run --ssh --approve
# PRODUCTION WRITES BLOCKED: MCU flashing is simulated and package changes use a JSON model.
# No independently qualified production Flasher/PackageAdapter exists.
# --approve cannot override this block; only --lab-root is supported.

python3 -m q2m run --lab-root /nonexistent
# MUTATING OPERATIONS ARE DISABLED. This build performs read-only analysis.

python3 -m q2m restore --approve
# restore ist ausschließlich mit --lab-root <Verzeichnis> verfügbar.
```

`finalize` verhält sich wie `run`. Das Freigabe-Flag `--approve` öffnet diese Schranke **nicht** — es gibt keinen Schalter, der sie umgeht. Wer den Downgrade will, nimmt das Runbook; wer ihn automatisieren will, baut die fehlenden, unabhängig qualifizierten Adapter (Flasher, PackageAdapter) und hebt die Sperre im Code auf, nicht per Flag.

## Firmware-Store

`firmware list` und `firmware verify` arbeiten auf einem Verzeichnis mit den offiziellen Assets (Standard: `../firmware` relativ zum Repo, überschreibbar über die Konfiguration). Gemessener Stand:

```
Q2_V1.1.1.zip: verified
QD_Q2_01.01.02.04.zip: verified
QD_Q2_01.01.03.04.zip: verified
Q2_V1.1.0.zip: missing (not downloaded yet)
KLP_IMG_QD_Q2_V1.0.1_20250505_Release(1).7z: verified
```

`verify` endet mit Exit 1, solange ein Asset fehlt — das ist die gewollte Rückmeldung, kein Abbruchfehler.

## Exit-Codes (einheitlich)

| Code | Bedeutung |
|---|---|
| `0` | Befehl ausgeführt, Ergebnis gedruckt |
| `1` | Voraussetzung fehlt (SSH-Master, Umgebung, unvollständiger Firmware-Store) |
| `2` | Gerät nicht lesbar / kein Zugang |
| `3` | verweigert: gesperrter Pfad oder fehlende Qualifikation |

Ein Agent wertet die Codes aus, nicht die Prosa: `0` heißt weiter, alles andere heißt anhalten und den Grund melden.

## Grenzen

- Keine Schreibvorgänge, kein Flash, kein Paketwechsel, kein Dienststopp über dieses Werkzeug.
- `detect` liefert nur, was die laufende Firmware über Moonraker und SSH preisgibt; ein gestopptes Klipper bedeutet keine MCU-Versionen.
- `plan` ist eine Entscheidungshilfe je Komponente, keine Freigabe.

Wer den Stand des Werkzeugs verändern will, liest `review-remediation.md`: dort stehen die offenen Befunde und die Bedingungen, unter denen der Produktivpfad wieder geöffnet werden darf.

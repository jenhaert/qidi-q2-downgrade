# Review remediation — feste Befund-Matrix

Stand: 2026-12-06. Ausgangs-HEAD: `b16bff8e39ea7aacd0cd4d13fb4d0ab2eff22cd7`.
Phase 1 (Sicherheitsgate), Phase 2, Phase 3a–3d und Phase 4a/4b sind im Arbeitsbaum;
unabhängiges Endreview und weitere Phase-3-Teile stehen aus. Die ursprüngliche
Matrix unten ist durch die datierten Ergänzungen am Dokumentende zu lesen.
Keine produktiven Writes, kein Druckerkontakt, kein Live-detect, kein USB und
kein fremder Installer wurden für diese Phase ausgeführt. Kein Commit.

## Sicherheitsgrenze / Phase 1

`q2m --ssh --approve run` und `q2m --ssh --approve finalize` brechen mit
Exitcode 3 und `PRODUCTION WRITES BLOCKED` ab, **vor** Referenzvalidierung,
SSHHost-Erzeugung und Progress-Erzeugung. Gleichzeitiges `--lab-root` hebt
`--ssh` nicht auf. `--approve` qualifiziert keine Adapter.

Die Engine akzeptiert ausschließlich den konkreten `LocalHost` mit einem
Verzeichnisroot ungleich `/`, ohne `..`-Pfadkomponenten. SSHHost, unbekannte
Hosts und LocalHost-Unterklassen werden abgewiesen. Konstruktor sowie
`run`, `finalize`, `restore_modern` prüfen die Grenze. Das ist eine bewusste
Allowlist, keine Python-Sandbox. Lab-Roots sind vertrauenswürdige Fixtures;
Filesystem-/Symlink-Escape-Härtung ist damit nicht bewiesen.

Es gibt **keine** produktiv qualifizierte Flasher-/PackageAdapter-Kombination.
Auch ein anderer Flasher, Simulator-Unterklassen oder `production_ready=True`
öffnen den SSH-Pfad nicht: dessen Paketoperationen bleiben JSON-Modell.
Spätere Freigabe erfordert echte Implementierungen, unabhängige Qualifikation
und eine separat reviewte Änderung dieser Grenze — keinen Freigabe-Schalter.
SSH-Transport-Laborläufe über die Engine sind dadurch ebenfalls gesperrt.
Direkte SSHHost-Primitiven sind keine Sicherheits-Sandbox und wurden nicht
umgebaut; sie dürfen außerhalb dieses Gates nicht produktiv benutzt werden.

## Befund-Matrix (IDs bleiben für die Folgephasen stabil)

| ID | Befund | Status | Nachweis / erforderliche Tests | Limitierung / nächster Schritt |
|---|---|---|---|---|
| 1 | Produktiver Simulator | Phase 1 implementiert; Endreview offen | `tests/test_production_gate.py`: echter CLI-Dispatch für run/finalize, Setup-Fallen; direkte SSHHost-Engine mit Simulator, Unterklasse und unbekanntem Flasher; Rebinding-Prüfungen | Produktive Migration bleibt gesperrt; kein echter Flash implementiert |
| 2 | Vollständiger Host-Restore | OFFEN — Phase 2 | Vorreview `restore file sentinels`; neue Vorher/Nachher-Sentineltests für alle Hoständerungen nötig | Derzeit keine vollständige Wiederherstellung von Units, Umgebungen, sudoers, Factory-Komplement, Paket- und Dienststatus |
| 3 | MCU rollback: failed-Status, Version, Sandbox | OFFEN — Phase 2 | Vorreview `restore flash failure`; failed/unclear/ACK-Verlust, Identify-Abweichung, Sandbox-/Journalerhalt testen | Kein Restore-Erfolg ohne bestätigte MCU-Version; keine Recoverydaten vorzeitig verbrauchen |
| 4 | Finalize nach Superuser | OFFEN | Drift-/Superuser-Konfiguration und Recovery-Erreichbarkeit nachweisen | Bestehende finalize-Tests sind kein Nachweis für verändertes Superuser-System |
| 5 | Hash/Exec-Bindung bei moving main | Phase 4b Laborkern implementiert; Review/produktive Integration OFFEN | Echte Linux-Seals; exakter Original-AIO-Pin; eindeutige lokale Dispatchableitung; zwei frisch geprüfte FDs; dynamischer A/B- und No-Fallback-Test | Kein Originalinstaller ausgeführt; nur BunnyBox-Dispatch gebunden, weitere Downloads und produktiver PTY-/Installationsnachweis offen |
| 6 | Disclaimer vor Menü / PTY | Phase 4a Laborfix implementiert; Review offen | Disclaimer-first-Stub mit echtem `/dev/tty`, ANSI-Rauschen, Handoff und Prozessgruppen-/FD-Cleanup | Kein produktiver Installerpfad; Hash/Exec-Laborkern (5) siehe Phase 4b, produktive Integration bleibt offen |
| 7 | mkdir/mv ACK-Verlust / Resume | Phase 3b/3c implementiert; Review offen | `test_resume_safety.py` und `test_resume_operations.py`: Snapshot-Publish, move/remove/mkdir applied → ACK lost, neuer Engine-/Journalreader | Eigene, run-/snapshotgebundene Intents und Inhaltsprüfung; done-skips/Flash-Resume ausdrücklich noch offen |
| 8 | Zielbindung, atomisches Journal/Lock, done revalidieren | OFFEN | Vorreview `journal skip and finalize drift`; zwei Ziele/Prozesse, kaputte Writes, Drift testen | Progress bleibt bisher nicht zielgebunden/atomar/gesperrt; skip ist kein Iststand-Nachweis |
| 9 | JSON-Paketmodell | Produktiv durch Phase 1 abgeschirmt; Adapter OFFEN | Direkte SSHHost-Engine auch mit unbekanntem Nicht-Simulator abgewiesen | JSON install/remove sind kein dpkg; echten Adapter nicht improvisiert |
| 10 | mks-Privilegien | OFFEN | Unprivilegiertes Labor mit realistischen Rechten und kontrollierter Eskalation nötig | root-Laborbelege qualifizieren mks nicht |
| 11 | Vertrauenswürdige Firmware-Manifesthashes | OFFEN | Unabhängig vertrauenswürdig gepinnte Sollhashes und Manipulationstests nötig | Berechnung aus Eingabedatei ist kein Vertrauensanker; keine neuen Hashes erfunden |
| 12 | Detect-Layout | OFFEN | Fehl-/Mischlayout-Fixtures, explizite Layoutvalidierung nötig | Diese Phase hat weder detect umgebaut noch live ausgeführt |
| 13 | CLI-Flag-Reihenfolge und Restore-Einstieg | OFFEN; Sicherheit bei beiden Ordnungen belegt | Prefix-Flags erreichen Dispatch/Gate (Exit 3); Suffix-Flags aktuell Parserabbruch (Exit 2), kein Setup | Dokumentierte Suffix-Form noch nicht repariert; kein Restore-CLI hinzugefügt |
| 14 | Socket-only fail-closed | OFFEN; produktive Engine vor Transport gesperrt | Fehlender/toter Master darf niemals neue Verbindung aufbauen; isolierte Transporttests nötig | SSHHost `_base_argv` unverändert; Produktionsgate ersetzt keine Socket-Härtung |

## Recovery-Erreichbarkeit (keine neue Gerätequalifikation)

| Zustand | Erreichbarer Weg / Voraussetzung | Aktuelle Bewertung |
|---|---|---|
| Unveränderter Drucker, vor Migration | Kein Restore erforderlich; produktive Migration gesperrt | Diese Phase verändert den Drucker nicht |
| Labor, vor MCU-Flash mit Sandbox | `restore_modern()` per Python-Engine | Strukturtest vorhanden, vollständiger Host-Restore weiterhin offen (2) |
| Nur Mainboard legacy | Fortsetzung oder moderner Host plus bestätigter Mainboard-Rollback | Nur Modell; Fehler-/Version-/Sandbox-Sicherheit offen (3) |
| Beide MCUs legacy | Moderner Host plus beide bestätigten Rollbacks; ggf. externe Recovery | Nur Modell; keine Zusage produktiver Erreichbarkeit (2,3,11) |
| SSH weg, Sandbox noch vorhanden | Reconnect nötig; danach validierter Resume/Restore | Ohne SSH kein Software-Restore erreichbar; ACK-/Journalbefunde offen (7,8,14) |
| Nach Superuser, vor finalize | Unverbrauchten Restore-Punkt und tatsächliche Superuser-Revert-Möglichkeit prüfen | Reihenfolge und Abhängigkeiten ungeklärt (4,5,6) |
| Nach finalize / Sandbox weg | Dokumentierter RKFW-/physischer Recoveryweg, separat prüfen und autorisieren | Kein billiger Software-Restore; keine Hardwarevalidierung dieser Phase |

## Reproduzierbare Verifikation

Rohlogs: `/var/home/jensh/.hermes/cache/scratch/q2-remediation-phase1-gpt/`.
Runner `run_tests.py`: unittest discovery; SSH/Installer-Unterprozesse gesperrt;
nur Scratch-systemctl-Stub, Scratch-Menü-Stub, curl `file://` innerhalb Scratch
und ein lesendes `git show` des gepinnten lokalen AIO sind erlaubt.
Zusätzlich Bubblewrap: `/` read-only, nur eigenes Scratch read-write,
`--unshare-net`, privates `/dev`, `/proc`; Bytecode aus. Kein SSH-Agent/Socket
wurde verwendet. Bestehende fremde Skripte wurden nur lesend analysiert.

| Lauf | Ergebnis | Log |
|---|---|---|
| Erste Isolation-Baseline | 60 Tests, 4 Harness-Fehler, Exit 1: zunächst fehlende Freigaben nur für lokale Stub-/file://-Operationen | `baseline.log` |
| Korrigierte Baseline, vor Sourcefix | 60/60, Exit 0 | `baseline-corrected.log` |
| RED, vor Sourcefix | 6 Tests, 13 Subtest-Fehlschläge, 0 Errors, Exit 1 | `red.log` |
| Erster Fixversuch | 6 Tests, 1 Subtest-Fehlschlag; `/home/..` muss wegen Symlinkauflösung explizit blockiert werden | `green.log` |
| GREEN final | 6/6, Exit 0 | `green-final.log` |
| Ganze Suite final | 66/66, Exit 0 | `full-suite-final.log` |

Vorreview-Repros bleiben unverändert unter
`/var/home/jensh/.hermes/cache/scratch/q2-review-gpt-fmqbitgp/`.
Sie wurden für die offenen Befunde gelesen, nicht als neue Phase-1-Tests
umetikettiert. Das unabhängige Review soll mit frischem Kontext und originaler
Methodik erfolgen; dieser Implementer liefert keine unabhängige Freigabe.

## Präzise Übergabe Phase 2: Restore

1. Gate geschlossen lassen; keine produktiven/Hardwaretests, kein neuer
   Installer und keine Live-Erkennung. Nur isolierte Fixtures/Container.
2. RED: Vorreview `restore file sentinels` und `restore flash failure` als
   dauerhafte Tests übernehmen. Byte-/Mode-/Owner-/Symlink-Sentinels für alle
   vom Run berührten Hostpfade und vorher aktive/enabled/masked Dienste sowie
   Paketstatus setzen. Original vorhandene und neu erzeugte Dateien trennen.
3. Vollständigen Host-Restore gegen echte Vorheraufnahme implementieren,
   inklusive Units, Environment, sudoers, Factory-Komplement, Nutzer-/Gruppen-
   Änderungen, Paket-/Dienstzustand; kein pauschales Löschen fremder Dateien.
4. MCU-Rückweg separat: failed/unclear/Timeout, tatsächliches Identify und
   Versionsvergleich nach Flash. Sandbox und Journal bei Fehler erhalten;
   atomaren Abschluss erst nach belegtem Host- UND MCU-Endzustand definieren.
5. Unterbrechung an jedem Restore-Mutationspunkt testen, mehrfacher Resume,
   kein falsches restored/finalized. Danach Grünlauf und vollständige Suite.
   CLI-Restore und Journal-Locking nicht nebenbei halb implementieren.
6. Kein Commit vor unabhängigem Endreview; Factoryreferenzen nicht stagen.

## Ergänzung Phase 2 / Phase 3c — 2026-12-06

Die Gesamtverifikation unten umfasst die vorhandenen Phase-2-Tests in
`test_restore_recovery.py` (Host-Roundtrip, fehlgeschlagener/unklarer Flash,
Identify-Abweichung, Journal-/Sandboxerhalt). Das ist Labor-/Modellabdeckung,
keine unabhängige Freigabe und keine Qualifikation echter Geräteadapter.

Phase 3c ändert ausschließlich Backup-move und Structure-Swap:

- Vor move/remove/mkdir werden atomar gespeicherte Intents mit Ziel-/Runbindung
  und Snapshotdigest angelegt und bei Resume exakt verglichen.
- Backup verlangt genau einen Baum (Quelle oder Ziel). Der gesamte Baum muss
  der gebundenen Baseline entsprechen: Pfadmenge, Typen, Bytes einschließlich
  ISO, Linkziele, Mode/UID/GID. atime/mtime werden bewusst nicht verglichen.
  Beide/kein Baum, leeres Ziel, zusätzliche/veränderte Daten oder Aliaslinks
  führen zu `diagnostic-halt`, nicht zu verschachteltem `qidi/qidi`.
- Ein bereits angewendetes move wird nur mit eigenem durable Intent bestätigt.
  Structure-Swap beginnt nur mit erwartetem `/home/mks -> /home/qidi` und
  gültigem Backup bei abwesender moderner Quelle. Ein fehlender Link ist nur
  nach aufgezeichnetem remove akzeptabel; ein vorhandenes leeres reales mks
  nur nach eigenem mkdir-Intent. Fremde/unklare Inhalte werden nie gelöscht.
- Die drei ACK-Verlust-Regressionen rufen erst das originale Hostprimitiv auf
  und werfen danach `HostConnectionError`. Danach: neuer Engine, `Progress`
  von Disk, neuer Simulatoradapter mit derselben dauerhaften Gerätezustandskopie.
  move/remove/mkdir werden jeweils genau einmal beobachtet, Intents bereits
  vor dem Write aus der Journaldatei gelesen.

Verifikation mit unverändertem SafetyRunner in
`/var/home/jensh/.hermes/cache/scratch/q2-remediation-phase3-gpt/`:

| Lauf | Ergebnis | Log |
|---|---|---|
| RED vor Phase-3c-Sourcefix | 14 Tests: 11 Failures, 1 Error (fehlender Baum verursachte unkontrolliertes FileNotFoundError), Exit 1 | `phase3c-red.log` |
| GREEN nach Sourcefix | 14/14, 0 Failures/Errors, Exit 0 | `phase3c-green.log` |
| Gesamtsuite inkl. fünf weiterer Sicherheitsregressionen | 109/109, 0 Failures/Errors, Exit 0 | `phase3c-full-suite.log` |

Alle Testläufe: Bubblewrap `/` read-only, ausschließlich das benannte Scratch
read-write, `--unshare-net`, privates `/dev`, `/proc`, Python `-B`. Kein echtes
SSH, keine Hardware/USB, kein fremder Installer; Factoryreferenzen unverändert.
CLI-SSH und striktes LocalHost-Gate bleiben geschlossen/unverändert.

## Ergänzung Phase 3d — 2026-12-06

Done ist kein Iststand-Nachweis mehr: `resume_checks.revalidate()` prüft vor
jedem Resume die konsistente Journal-Prefixkette, Firmwarehashes,
Snapshotintegrität und Ziel-/Runbindung sowie alle bereits erreichten
kritischen Nachbedingungen. Backupdone verlangt den unveränderten vollständigen
qidi-Baum; swapdone ein reales mks-Verzeichnis. Installierte Dateien/Links,
Paketmodell, Unit-/Environmentbytes und Dienststatus, Konten/Privilegien,
konvertierte Konfiguration/Daten und generierte MCU_ID werden phasenbewusst
geprüft. Nur exakte, beabsichtigte spätere Überschreibungen sind zulässig;
bei teilweise angewendetem Folgeschritt sind alte oder finale Sollbytes erlaubt.
Skip-Prüfung stoppt keine Dienste und repariert Drift niemals destruktiv.
Ein vollständiger Run ruft `_validate_state()` frisch auf.

Flash prüft alle drei MCU-Versionen vor dem ersten Write. Eigene Flashintents
und unabhängig identifizierte Zielversionen werden run-/snapshotgebunden
persistiert. ACK-Verlust/Timeout/unclear hält diagnostisch an; neuer Adapter
und neuer Progressreader erkennen bereits angewendetes Flash ohne Wiederholung.
Zurückgesetzter Simulator ist keine neue Baseline: Drift nach bestätigtem Flash
hält an. Das ursprüngliche SimulatedFlasher-Modell bleibt unverändert. Andere
Adapter erhalten ausschließlich die exakt gehashten Firmwarebytes über
`flash_image`; kein Hardwareadapter wurde implementiert oder qualifiziert.
Box und Bootloader werden nicht geschrieben.

Finalize prüft vor Sandboxverbrauch Snapshot, Backup und Zielzustand frisch,
inklusive MCU_ID und unabhängig identifizierter MCU-Versionen. Fehlende/kaputte
Sicherung oder Drift verbraucht keinen Restorepunkt. Vollständige
Superuser-/Geräteabnahme (Befund 4) bleibt ausdrücklich späterer Scope.
Der CLI-Labortest dokumentiert nun auch den echten Reset-Simulator-Fehler:
frisches Baseline-Modell darf nicht finalisieren; Erfolg wird nur mit tatsächlich
übernommenem Gerätezustand des vorherigen Runs geprüft. CLI/Gates unverändert.

| Lauf | Echtes Ergebnis | Log im Phase-3-Scratch |
|---|---|---|
| RED vor Sourcefix | 21 Tests, 17 Failures, 1 Error, Exit 1 | `phase3d-red.log` |
| Erster GREEN-Versuch | 21 Tests, 1 Failure (Test übernahm Zustand zwischen Prefixen nicht), Exit 1 | `phase3d-green.log` |
| GREEN final inkl. dauerhafter JSON-DeviceState/Byteadapter | 25/25, 0 Failures/Errors, Exit 0 | `phase3d-green-final.log` |
| Erste Gesamtsuite | 134 Tests, 1 Error: bisheriger CLI-Test vertraute Reset-Simulator, Exit 1 | `phase3d-full-suite.log` |
| Gesamtsuite final | 134/134, 0 Failures/Errors, Exit 0 | `phase3d-full-suite-final.log` |

Alle Läufe mit unverändertem SafetyRunner, Bubblewrap root read-only, nur
benanntes Scratch read-write, unshare-net, privates dev/proc und Python -B.
Kein Druckerkontakt, SSH, USB, fremder Installer oder Commit. Frühere
Arbeitsbaumänderungen und Factoryreferenzen bleiben erhalten. Befunde 7/8 sind
im Labormodell implementiert; unabhängiges Endreview bleibt offen, keine
produktive Freigabe und kein vollständiger Target-/Superuser-Nachweis.

## Ergänzung Phase 4a — 2026-12-06

Der Laborparser bestätigt ausschließlich den tatsächlichen engen Disclaimer-
Prompt, dann Menüoption 1. BunnyBox-Dialog und bedingte Happy-Hare-, Cleanup-,
Serial-, Config-, Sensor- und HelixScreen-Wizard-Prompts werden nicht beantwortet;
Unbekanntes hält als Handoff beziehungsweise Timeout fail-closed an.
`menu-returned`, EOF und Exit 0 sind keine abgeschlossene Installation:
`complete` bleibt false, Stage/Failure, natürlicher Exit und Cleanup-Exit sind
getrennt. Handoff beendet den Laborprozess; keine live fortsetzbare Sitzung.
Der produktive generische Einstieg `drive_option_1` verweigert jeden Start.

Cleanup terminiert die eigene Prozessgruppe, eskaliert bei ignoriertem TERM
mit KILL, wartet begrenzt und schließt PTY-FDs auch nach Fehler/Spawnfehler.
Vier zusätzliche Regressionstests decken unbekannte/bedingte Prompts,
Menürückkehr/Exit 0, TERM-ignorierende Kinder und Popen-FD-Fehler ab.
Das ursprüngliche Disclaimer-first-RED bleibt unverändert erhalten.

Rohlogs und unveränderter SafetyRunner:
`/var/home/jensh/.hermes/cache/scratch/q2-remediation-phase4-gpt/`.

| Lauf | Echtes Ergebnis | Log |
|---|---|---|
| Vorhandener Disclaimer-first RED | 9 Tests, 1 Failure (Timeout) | `phase4a-red-repro.log` |
| Zusätzlicher RED vor Driverfix | 13 Tests, 2 Failures, 10 Subtest-Errors | `phase4a-extra-red.log` |
| GREEN gezielt | 13/13, 0 Failures/Errors | `phase4a-targeted-green.log` |
| Gesamtsuite | 138/138, 0 Failures/Errors | `phase4a-full-green.log` |

Nur Bubblewrap root read-only/eigenes Scratch read-write, unshare-net,
privates dev/proc, Python -B und inert erzeugte Shell-Dialoge. Kein Drucker,
SSH, USB, Netz, echter Installer oder Commit. Frühere Phasen bleiben erhalten.
Gate CLOSED. Dies beendet nur den Driverfix, nicht Phase 4: Hasharchitektur,
Bindung geprüfter/ausgeführter Bytes und unabhängige Qualifikation bleiben offen.


## Ergänzung Phase 4b — 2026-12-06

**Ergebnis: Hash/Exec-Laborkern und tatsächlicher AIO-Dispatch gebunden;
keine produktive Installerfreigabe.** `drive_option_1` bleibt CLOSED.
`prepare_session(aio_bytes, bunnybox_bytes)` ist ein lokaler, separat vom
PTY-Dialogparser prüfbarer Ausführungspfad. Er nimmt weder ein freies Kommando
noch Environment-/FD-Overrides an. Der produktive PTY-/Gerätepfad und die
vollständige Superuser-Abnahme sind damit nicht implementiert/qualifiziert.

- `SealedArtifact` hält geprüfte Bytes in einem echten Linux-memfd mit
  WRITE/GROW/SHRINK/SEAL. Vor dem Ausführungsspec werden FD-Identität,
  vollständiger Hash, Länge und tatsächliche Kernel-Seals neu geprüft.
  Nachträgliches Schreiben, Verkleinern und Vergrößern schlagen real fehl.
- Das Original-AIO muss exakt SHA-256
  `edef7297430c09b54cf73ef6fae365a27c3653cd7cbf95627340af847a53bceb`
  entsprechen (`b7d88e7:Q2/aio_menu.sh`, nur lesend aus lokalem Git).
  Erst danach wird genau eine exakte `run_remote_script`-Funktion ersetzt.
  Geänderte, fehlende oder doppelte Funktion wird auch unter Testpin abgelehnt.
- Die lokal abgeleitete Funktion verzweigt **vor mktemp/fetch**, wenn
  `url == BUNNYBOX_INSTALLER`: `/bin/bash --noprofile --norc` liest direkt
  den numerisch gebundenen, geerbten versiegelten BunnyBox-FD. Der Returncode
  wird direkt zurückgegeben; auch bei kaputtem Kind-FD kein Re-Download oder
  Fallback. Das vollständige abgeleitete AIO wird ebenfalls versiegelt.
  Upstreamdateien werden nicht geändert.
- `SealedSession.metadata` hält Original-AIO-, abgeleiteten AIO- und
  BunnyBox-SHA-256 unveränderlich. `run()` kontrolliert **beide** FDs frisch
  unter Lifecycle-Locks unmittelbar vor dem Start und reicht nur diese weiter.
  BASH_ENV/ENV, Shelloptionen und exportierte Bashfunktionen werden durch ein
  festes minimales Environment nicht übernommen. Geschlossene, ungültige oder
  wiederverwendete FD-Nummern führen vor Popen zum Abbruch. Cleanup schließt
  keine fremden wiederverwendeten FDs; Erfolgs-/Fehlerpfade sind leakgeprüft.

### Runtimebefund und Herkunft der Konstanten

Der bestehende Artefakttest war unter Default-Python **3.14.9** rot, weil
`fcntl` die Namen nicht exportiert, nicht wegen fehlender Kernel-Seals.
Unter `/usr/bin/python3` **3.15.2** lief derselbe Test sofort mit echten Seals.
Vor numerischem Fallback wurden die tatsächlichen lokalen primären Header
`/usr/include/linux/fcntl.h` und `/usr/include/asm-generic/fcntl.h` gelesen:
BASE 1024, ADD BASE+9, GET BASE+10, SEAL 1, SHRINK 2, GROW 4, WRITE 8.
Rohbeleg mit Headerhashes: `phase4b-local-uapi-evidence.log`.
Dies ist **keine** Web-Verifikation durch den Auftraggeber.

Der Konstantenfallback ist auf explizite Linux-ABIs x86_64/aarch64 begrenzt;
real ausgeführt/qualifiziert wurde hier nur x86_64. F_ADD_SEALS und anschließende
F_GET_SEALS-/Hashprüfung müssen tatsächlich funktionieren. Keine ctypes-Seals,
kein übersprungener Test und kein veränderlicher Datei-Fallback. Unbekannte ABI,
Nicht-Linux oder Kernel-Seal-Fehler verweigern den betreffenden Pfad.

### Dynamischer Beleg und Grenzen

Die dynamisch ausgeführte Fixture enthält exakt dieselbe ursprüngliche
Dispatchfunktion wie das gepinnte AIO, sonst nur inerte Builtins und
Fetch-/mktemp-Fehlerwächter. Beide Quelldateien werden nach Vorbereitung durch
B ersetzt; echtes stdout bleibt ausschließlich `DUMMY_A\n`. Ein zweiter Lauf
schließt den Kind-FD innerhalb der inerten Shell und beweist Fehler ohne
Fetch-/mktemp-Fallback. Der echte gepinnte AIO wird nur vorbereitet und seine
Ableitung bytegenau verglichen, **niemals ausgeführt**.

Der SafetyRunner erlaubt über den FD-Pfad nur exakte DUMMY_A-Bytes oder die
zwei exakten inerten abgeleiteten Dispatch-Fixtures samt beiden geerbten,
echt versiegelten FDs. Keine allgemeine Bash-Freigabe. Die gepatchten
Fixture-Hashregister sind **TEST ONLY, keine Audit-Provenienz**. Die feste
produktive BunnyBox-Registry wurde nicht um Dummyhashes erweitert.

Weitere transitive Downloads (HelixScreen, Konfigurationen, Repositoryinhalte
usw.) sind ausdrücklich **nicht** durch diese BunnyBox-Bindung abgesichert.
Dies ist keine Sandbox gegen beliebiges Python im selben Prozess, rohe
konkurrierende FD-Manipulation oder fremde Prozesse. Kein realer Installer,
Drucker, SSH, USB oder Netz; keine vollständige Installation/Abnahme behauptet.

Rohlogs: `/var/home/jensh/.hermes/cache/scratch/q2-remediation-phase4-gpt/`.
Alle Tests unter Bubblewrap root read-only, ausschließlich diesem Scratch
read-write, `--unshare-net`, privatem dev/proc, Python `-B` plus Netzwerk- und
Subprozessguard. Der Runnercode bleibt unverändert; sein bereits vorhandener
FD-Hook verwendet die jetzt präzisierte exakte inerte Allowlist im Testmodul.

| Lauf | Echtes Ergebnis | Log |
|---|---|---|
| Default-Runtime-RED vor Konstantenfix | 1 Test, 1 Error wegen fehlendem Python-Attribut | `phase4b-artifact-red.log` |
| Dispatch-Tracer-RED vor Sessionimplementierung, Python 3.15 | 2 Tests, 1 Failure: fehlende Session; Artefakttest grün | `phase4b-dispatch-red.log` |
| Erster ausführender Dispatch-GREEN, Default-Python | 2/2, 0 Failures/Errors | `phase4b-dispatch-green.log` |
| Finale Artefakt-/Dispatch-/Sicherheitsregressionen, Python 3.14.9 | 11/11, 0 Failures/Errors | `phase4b-targeted-final.log` |
| Dieselben Regressionen, Python 3.15.2 | 11/11, 0 Failures/Errors | `phase4b-targeted-python315.log` |
| Vollständige Suite, Default-Python | 149/149, 0 Failures/Errors | `phase4b-full-suite.log` |
| Negative Kontrolle nach Sourcefix: Originalhashprüfung prozesslokal entfernt | 1 Test, 1 erwarteter Failure, 0 Errors | `phase4b-negative-source-hash.log` |
| Negative Kontrolle nach Sourcefix: BunnyBox-Hashprüfung prozesslokal entfernt | 1 Test, 1 erwarteter Failure, 0 Errors | `phase4b-negative-bunny-hash.log` |
| Negative Kontrolle nach Sourcefix: exakte/eindeutige Substitutionsprüfung prozesslokal entfernt | 1 Test, 3 erwartete Subtest-Failures, 0 Errors | `phase4b-negative-substitution.log` |

Die drei negativen Kontrollen sind ausdrücklich **nach** dem Implementierungs-
GREEN ausgeführte Mutationstests, kein vorimplementierungs-RED. Sie ändern nur
Prozessspeicher im isolierten Testrunner; Repositorycode und Guards bleiben
unverändert. Kein ungepinnter Inhalt wird dabei ausgeführt.

Frühere uncommitted Änderungen bleiben erhalten, keine Factoryänderungen,
kein reset/stash/stage/commit und kein Upstreamwrite. Unabhängiges Review
und produktive Integration/Qualifikation bleiben offen.

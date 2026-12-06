"""Single-command entry point for the QIDI Q2 migration assistant.

Modes: doctor, detect, firmware (list/verify), plan (dry-run).
Mutating modes exist as stubs and refuse to run until the user's explicit
release; nothing in this build writes to or reconfigures the printer.
"""

from __future__ import annotations

import argparse
import json
import sys

from . import detect, firmware, migration, migrate, progress, recovery, superuser
from .log import get_logger
from .write_safety import PRODUCTION_WRITE_GATE

APPROVAL_GATE = (
    "MUTATING OPERATIONS ARE DISABLED. This build performs read-only analysis "
    "only. The migration run requires the user's explicit release; until then "
    "no downgrade, flash, service or configuration change will be executed."
)


def cmd_doctor(args) -> int:
    logger = get_logger(verbose=args.verbose)
    probe = detect.SshProbe(args.host, args.socket)
    ok = True
    if probe.master_running():
        logger.info("SSH control master: running (socket %s)", probe.socket)
    else:
        logger.error("SSH control master NOT running — open an authenticated "
                     "master first; the assistant never handles credentials")
        ok = False
    logger.info("Python: %s", sys.version.split()[0])
    logger.info("Firmware store: %s (%s)", firmware.FIRMWARE_DIR,
                "exists" if firmware.FIRMWARE_DIR.is_dir() else "missing")
    verified = firmware.verify_local("Q2_V1.1.1.zip")
    logger.info("Q2_V1.1.1.zip: %s", verified.get("status"))
    print("doctor: " + ("OK" if ok else "FAILED"))
    return 0 if ok else 1


def cmd_detect(args) -> int:
    logger = get_logger(verbose=args.verbose)
    try:
        state = detect.probe(args.host, args.socket)
    except (RuntimeError, detect.SafetyError) as error:
        logger.error("%s", error)
        return 2
    if args.json:
        print(json.dumps(state, indent=2, ensure_ascii=False))
        return 0
    print(f"Host      : {state['host']}  (read-only probe)")
    print(f"Firmware  : {state['firmware']}  layout={state['layout']}")
    print(f"OS        : {state['os'].get('PRETTY_NAME')} ({state['arch']})")
    print(f"Home      : {state['home']} (mks symlink -> {state['mks_symlink']})")
    print(f"Disk free : {state['disk_free_kb'] and state['disk_free_kb'] // 1024} MiB")
    print("MCUs:")
    for role, info in state["mcus_vs_baseline"].items():
        det = info["detected"]
        print(f"  {role:10}: usb={str(det.get('usb') or '-'):44} "
              f"klippy_type={str(det.get('klippy_type') or '-'):12} "
              f"clock={str(det.get('klippy_clock_mhz') or '-')}MHz "
              f"[{'OK' if info['overall_ok'] else 'CHECK'}]")
        if info.get("note"):
            print(f"               note: {info['note']}")
    print(f"Services  : {', '.join(state['running_services']) or '(none matched)'}")
    print(f"Mods      : {[k for k, v in state['modifications'].items() if v] or 'none'}")
    print(f"THR section: {state['thr_section'] and state['thr_section'].splitlines()[0]}")
    return 0


def cmd_firmware(args) -> int:
    if args.action == "list":
        for name, entry in firmware.MANIFEST.items():
            print(f"{name}")
            print(f"  role    : {entry['role']}")
            print(f"  origin  : {entry['origin']}")
            print(f"  url     : {entry.get('url') or '(see origin)'}")
            print(f"  sha256  : {entry.get('sha256') or '(not recorded)'}")
            print(f"  verify  : {entry['verification']}")
            print()
        print("Reference sources:")
        for name, url in firmware.REFERENCE_SOURCES.items():
            print(f"  {name}: {url}")
        return 0
    if args.action == "verify":
        ok = True
        for name in firmware.MANIFEST:
            if not (firmware.FIRMWARE_DIR / name).exists() and name.endswith((".zip", ".7z")):
                print(f"{name}: missing (not downloaded yet)")
                continue
            result = firmware.verify_local(name)
            print(f"{name}: {result.get('status')}")
            ok = ok and result.get("status") == "verified"
        return 0 if ok else 1
    return 2


def cmd_plan(args) -> int:
    logger = get_logger(verbose=args.verbose)
    try:
        state = detect.probe(args.host, args.socket)
        logger.info("Live-Erkennung erfolgreich (ausschließlich lesend)")
    except (RuntimeError, detect.SafetyError) as error:
        logger.warning("Live-Erkennung nicht verfügbar (%s) — verwende "
                       "dokumentierte Baseline", error)
        state = {"firmware": "01.01.02.04", "layout": "q2_112",
                 "home": "/home/qidi", "mks_symlink": "/home/qidi",
                 "mcus_vs_baseline": {}}

    rows = migration.build_component_plan(state)
    print("Migrationsplan (TROCKENLAUF) — Ist / Soll / Entscheidung je Komponente")
    print("=" * 96)
    for row in rows:
        print(f"\n[{row['component']}]")
        print(f"  Ist           : {row['actual']}")
        print(f"  Soll          : {row['target']}")
        print(f"  Quelle        : {row['target_source']}")
        print(f"  Entscheidung  : {row['decision']}")
        reason = row["reason"]
        print(f"  Begründung    : {reason if len(reason) <= 420 else reason[:420] + '…'}")

    verdict = migration.path_verdict()
    print()
    print("=" * 96)
    print("Wege-Bewertung (WLAN / USB / Notfall):")
    for key in ("wlan", "usb_regular", "usb_mandatory", "emergency_emmc"):
        print(f"  {key:15}: {verdict[key]['verdict']}")
    print()
    print(f"Fazit: {verdict['conclusion']}")
    print()
    print("=" * 96)
    print("Konkrete Schrittreihenfolge (q2m run, hinter dem Freigabegate):")
    step_docs = {
        "preflight": "Ist-Zustand verifizieren (Layout, iso_version, Firmware-Hashes)",
        "stage_services": "Dienste stoppen (klipper, moonraker, qidi-client, algo_app, qidi-tuning, nginx, makerbase-mac/wlan0)",
        "backup_structure": "/home/qidi in Sandbox /root/q2_migration_backup sichern (Wiederherstellungspunkt)",
        "structure_swap": "/home/mks-Symlink entfernen, echtes Verzeichnis /home/mks anlegen",
        "install_legacy_tree": "1.1.1-Deb-Baum nach /home/mks entpacken",
        "package_switch": "Paketstatus qd-q2-system → qidi-q2-system 1.1.1; postinst-Besitz mks:netdev",
        "services_legacy": "Legacy-Units + Factory-EnvironmentFiles installieren; makerbase-client/klipper/klipper-mcu/moonraker/crowsnest/QIDILink-client aktivieren; qidi-client/qidi-tuning deaktivieren+maskieren",
        "users_privileges": "mks (1001:111) + Gruppen verifizieren; sudoers-Zeile 'mks ALL=(ALL:ALL) ALL' restaurieren",
        "data_conversion": "Legacy-Konfiguration (1.1.1), saved_variables-Defaults (117 Schlüssel, slot-1), Legacy-Datenbank; Gcodes erhalten",
        "mcu_flash": "Mainboard → 1.0.4, Toolhead → 1.0.5 (je Iststands-Prüfung vor Flash); Box überspringen; Bootloader unangetastet",
        "mcu_detect": "MCU_ID.cfg aus der erkannten Mainboard-Serie erzeugen (mcu-id.sh-Logik)",
        "validate": "Gesamtvalidierung (Struktur, Dienste, ExecStart-Pfade, Pakete, Daten, MCU)",
    }
    for number, step in enumerate(migrate.STEP_ORDER, 1):
        print(f"  {number:2}. {step:20} {step_docs[step]}")
    print()
    print("Abschluss NACH deiner Geräteabnahme (separat, nicht im automatischen Lauf):")
    print("  q2m finalize --approve   entfernt die Sandbox — letzter günstiger Restore-Punkt;")
    print("                           danach bleibt als Rückfallebene nur das RKFW-Recovery-Image")
    print()
    print("Firmwaredateien (SHA-256):")
    print("  QD_Q2_MCU  Mainboard → KLP_MCU_MAIN_V2_1.0.4 : eac766bab0ba71cff1ec4a09ea51ad4d80bd0f6996466d8818e02412ba90df70")
    print("  QD_Q2_THR  Toolhead  → KLP_MCU_THR_V2_1.0.5  : e114de22c629167381b68eb6e47b2a8dc93ee98fb2fbdb3c828f95a224c8f8b")
    print("  Box V2 1.1.3 : KEIN Flash (bytegleich in allen Paketen, c09aa5e0…4ba9); QIDI-Bootloader bleiben unangetastet")
    print("  Rückkehr-Flash (modern, falls die Struktur zurückgerollt wird):")
    for role, (version, filename, digest) in migrate.MODERN_MCU_TARGETS.items():
        print(f"    {role:10} {version:12} {filename} {digest[:16]}…")
    print()
    print("Rückkehr pro Flash-Zwischenstand:")
    for key, entry in migrate.RETURN_PATHS.items():
        print(f"  [{key}] Zustand: {entry['state']}")
        print(f"      Rückkehr : {entry['return']}")
    print()
    print("Prüfungen nach dem Neustart:")
    print("  - MCU-Erkennung: Mainboard V2_1.0.4, Toolhead 1.0.5, Box 1.1.3")
    print("  - MCU_ID.cfg aus erkannter Serie; Klipper-Start ohne Protokollfehler")
    print("  - Dienste: makerbase-client/klipper/klipper-mcu/moonraker aktiv; qidi-client maskiert")
    print("  - /home/mks echtes Verzeichnis; Legacy-Konfiguration mit slot-1-Defaults")
    print()
    print("Superuser-Phase (erst nach Abnahme des regulären 1.1.1-Systems):")
    for step in superuser.build_plan():
        label = (step.get("description") or step.get("action")
                 or json.dumps({k: v for k, v in step.items()
                                if k != "id"}, ensure_ascii=False))
        print(f"  - {step['id']}: {str(label)[:110]}")
    print()
    print("BunnyBox-Version vor Ausführung prüfen (der AIO-Pin verweist auf main):")
    print(f"  Installer-URL: {superuser.BUNNYBOX_INSTALLER_URL}")
    print("  Der Bunny-Loader-URL ist eine MOVING main-Referenz; das Repository")
    print("  hat keinen Versionsmarker — Identität = SHA-256 gegen den lokal")
    print("  geprüften Stand. q2m prüft den Hash VOR der ersten Ausführung:")
    for digest, label in superuser.AUDITED_BUNNYBOX.items():
        print(f"    auditiert: {digest[:24]}… = {label}")
    print("    Status 'unaudited' → neuer Stand muss erst geprüft werden.")
    print("  Steuerung: PTY-Treiber (InstallerPtyDriver) — das Menü liest /dev/tty,")
    print("  stdin-Piping ist nachweislich wirkungslos (Negativtest in der Suite).")
    print()
    print(APPROVAL_GATE)
    return 0


def cmd_recovery(args) -> int:
    """Print the emergency procedure and inspect only a local archive."""
    print("Notfallwiederherstellung (nur Dokumentation, keine Ausführung)")
    print("=" * 72)
    for step in recovery.render_procedure():
        print(step)
    print()
    print("Lokales Recovery-Image:")
    print(json.dumps(recovery.verify_local_image(), indent=2, ensure_ascii=False))
    print()
    print(APPROVAL_GATE)
    return 0


def _build_refs(args, repo_refs, firmware_root):
    """Assemble the engine reference dict for run/finalize."""
    import hashlib
    from pathlib import Path
    legacy_tree = args.legacy_tree or str(
        firmware_root / "extracted/Q2_V1.1.1/rootfs-1.1.1/home/mks")
    complement = str(repo_refs / "factory-complement")
    database = args.database or str(repo_refs / "database")
    mcu = args.mcu_fw or str(firmware_root / "extracted/Q2_V1.1.1/QD_Q2_MCU")
    thr = args.thr_fw or str(firmware_root / "extracted/Q2_V1.1.1/QD_Q2_THR")
    # Authenticate selected firmware against independent, immutable pins before
    # host construction or journal creation. Never let a file pin itself.
    for role, filename in (("mainboard", mcu), ("toolhead", thr)):
        entry = firmware.LEGACY_COMPONENTS[role]
        try:
            image = Path(filename).read_bytes()
        except OSError as exc:
            print(f"Firmware {role} nicht lesbar: {exc}")
            return None
        if (len(image) != entry["size"] or
                hashlib.sha256(image).hexdigest() != entry["sha256"]):
            print(f"Firmware {role}: Größe/Hash stimmt nicht mit dem Komponentenpin überein")
            return None
    required = {"legacy_tree": legacy_tree, "database": database}
    missing = [k for k, v in required.items() if not Path(v).exists()]
    if missing:
        print(f"Fehlende Referenzen: {missing} (--legacy-tree/--database/"
              "--mcu-fw/--thr-fw)")
        return None
    return {
        "legacy_tree": legacy_tree,
        "factory_complement": complement,
        "units_dir": str(repo_refs / "units"),
        "env_dir": str(repo_refs / "env"),
        "legacy_config_dir": str(repo_refs / "legacy-config"),
        "sudoers": str(repo_refs / "sudoers"),
        "database": database,
        "firmware_mainboard": (mcu, firmware.LEGACY_COMPONENTS["mainboard"]["sha256"]),
        "firmware_toolhead": (thr, firmware.LEGACY_COMPONENTS["toolhead"]["sha256"]),
    }


def _make_ssh_host(args):
    from .ssh_host import SSHHost
    return SSHHost(args.host, socket=args.socket, user=args.ssh_user,
                   systemctl_cmd=("systemctl",))


def _run_engine(args, *, finalizing: bool = False, restoring: bool = False):
    """Shared production gate and controlled operator-error boundary."""
    # Before references, host construction or even progress-directory creation.
    if args.ssh:
        print(PRODUCTION_WRITE_GATE)
        return 3
    from .migrate import DiagnosticHalt
    from .progress import JournalError
    try:
        return _run_lab_engine(args, finalizing=finalizing, restoring=restoring)
    except (DiagnosticHalt, JournalError) as exc:
        print(json.dumps({"status": "diagnostic-halt"}, ensure_ascii=False))
        print(f"DIAGNOSE ANGEHALTEN: {exc}")
        return 4


def _run_lab_engine(args, *, finalizing=False, restoring=False):
    from pathlib import Path
    from .migrate import DiagnosticHalt, MigrationEngine, SimulatedFlasher
    from .progress import Progress
    repo = Path(__file__).resolve().parent.parent
    repo_refs = repo / "references"
    firmware_root = repo.parent / "firmware"
    refs = _build_refs(args, repo_refs, firmware_root)
    if refs is None:
        return 2
    if args.lab_root:
        from .host import LocalHost
        host = LocalHost(root=args.lab_root,
                         systemctl_cmd=tuple(args.systemctl.split()))
        progress_store = Progress(Path(args.lab_root) / "q2m-progress.json")
    else:
        print(APPROVAL_GATE)
        print("Kein Ziel gewählt: --ssh (Drucker, nur nach Freigabe) oder "
              "--lab-root <Verzeichnis> (Labor).")
        return 3
    reset_adapter = SimulatedFlasher()
    engine = MigrationEngine(host, reset_adapter, progress_store, refs)
    if restoring:
        # Every normal CLI invocation creates a reset model. It is not device
        # evidence after any flash intent. Check that veto under the engine's
        # target lock, not against a stale journal read here. Only test-boundary
        # factories can substitute an independently continued fixture adapter;
        # no flag, journal entry or persisted version can qualify this model.
        restored = engine.restore_modern(require_unflashed=engine.flasher is reset_adapter)
        if not restored:
            raise DiagnosticHalt("restore: no valid retained recovery snapshot (or finalized history)")
        result = {"status": "restored", "report": engine.report}
    elif finalizing:
        result = engine.finalize()
    else:
        result = engine.run()
    print(json.dumps({"status": result["status"]}, ensure_ascii=False))
    for line in result["report"]:
        print(f"  {line}")
    if result["status"] == "diagnostic-halt":
        print(f"DIAGNOSE ANGEHALTEN: {result['reason']}")
        return 4
    if result["status"] == "connection-lost":
        print("VERBINDUNG VERLOREN — Wiederaufnahme nach Reconnect mit demselben"
              " Befehl (alle Schritte sind idempotent).")
        return 5
    return 0 if result["status"] in ("complete", "finalized", "restored",
                                     "already-finalized") else 2


def cmd_run(args) -> int:
    logger = get_logger(verbose=args.verbose)
    if not args.approve:
        print(APPROVAL_GATE)
        print("Starte mit --approve erst nach deiner ausdrücklichen Freigabe.")
        return 3
    if not args.ssh and not args.lab_root:
        print(APPROVAL_GATE)
        print("Kein Ziel gewählt: --ssh (Drucker, nur nach Freigabe) oder "
              "--lab-root <Verzeichnis> (Labor-Codepfad).")
        return 3
    return _run_engine(args)


def cmd_finalize(args) -> int:
    logger = get_logger(verbose=args.verbose)
    if not args.approve:
        print(APPROVAL_GATE)
        print("finalize entfernt die Sandbox — den letzten günstigen "
              "Restore-Punkt. Nur nach deiner Geräteabnahme ausführen.")
        return 3
    if not args.ssh and not args.lab_root:
        print(APPROVAL_GATE)
        print("Kein Ziel gewählt: --ssh (Drucker, nur nach Freigabe) oder "
              "--lab-root <Verzeichnis> (Labor-Codepfad).")
        return 3
    return _run_engine(args, finalizing=True)


def cmd_restore(args) -> int:
    """Restore the retained LAB baseline; never dispatch to hardware."""
    if not args.approve:
        print(APPROVAL_GATE)
        print("restore benötigt --approve; die Sandbox bleibt erhalten.")
        return 3
    if not args.ssh and not args.lab_root:
        print("restore ist ausschließlich mit --lab-root <Verzeichnis> verfügbar.")
        return 3
    return _run_engine(args, restoring=True)


def _add_common_arguments(parser, *, suppress_defaults=False):
    def add(*flags, default=None, **kwargs):
        # Absent suffix options must not erase already-parsed prefix values.
        parser.add_argument(*flags, default=(argparse.SUPPRESS if suppress_defaults
                                            else default), **kwargs)

    add("--host", default=detect.DEFAULT_HOST)
    add("--socket", default=detect.DEFAULT_SOCKET)
    add("--verbose", "-v", action="store_true", default=False)
    add("--approve", action="store_true", default=False,
        help="explicit release flag for run/finalize/restore")
    add("--ssh", action="store_true", default=False,
        help="production SSH transport (printer, approval required)")
    add("--ssh-user", default="mks",
        help="SSH user for --ssh (default: mks)")
    add("--lab-root", help="local fixture root for the lab code path")
    add("--legacy-tree")
    add("--database")
    add("--mcu-fw")
    add("--thr-fw")
    add("--systemctl", default="systemctl",
        help="systemctl command (path) for service operations")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="q2m", description="QIDI Q2 migration and superuser setup assistant")
    _add_common_arguments(parser)
    common = argparse.ArgumentParser(add_help=False)
    _add_common_arguments(common, suppress_defaults=True)
    sub = parser.add_subparsers(dest="mode", required=True)

    sub.add_parser("doctor", parents=[common], help="check connection and environment").set_defaults(func=cmd_doctor)

    p_detect = sub.add_parser("detect", parents=[common], help="analyse the printer (read-only)")
    p_detect.add_argument("--json", action="store_true")
    p_detect.set_defaults(func=cmd_detect)

    p_fw = sub.add_parser("firmware", parents=[common], help="firmware manifest and verification")
    p_fw.add_argument("action", choices=["list", "verify"])
    p_fw.set_defaults(func=cmd_firmware)

    p_plan = sub.add_parser("plan", parents=[common], help="show the migration plan")
    p_plan.add_argument("--dry-run", action="store_true")
    p_plan.set_defaults(func=cmd_plan)

    p_recovery = sub.add_parser(
        "recovery", parents=[common], help="show the read-only eMMC emergency procedure")
    p_recovery.set_defaults(func=cmd_recovery)

    sub.add_parser("run", parents=[common], help="execute the migration (gated)").set_defaults(func=cmd_run)
    sub.add_parser("finalize", parents=[common], help="consume the sandbox after device acceptance (gated)").set_defaults(func=cmd_finalize)

    sub.add_parser("restore", parents=[common], help="restore retained LAB baseline (approval required; reset model refused after flash)").set_defaults(func=cmd_restore)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())

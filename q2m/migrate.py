"""The reverse-migration engine: 01.01.02.04 (q2_112) → 1.1.1 (legacy_mks).

Runs through the same step sequence that 'q2m run' will use after the user's
explicit release. In this build it is exercised against a LocalHost fixture
(a lab tree or a temporary directory) with a simulated MCU flasher — no
printer is ever contacted. Every step is idempotent: the progress store is
the fast path, and each step re-verifies the actual state before acting, so
an interrupted run (including an unclear flash result) resumes by checking
the current state first. The structure swap keeps a sandbox backup that
'restore_modern()' can turn back until 'cleanup' consumes it — the last
restore point that needs no service port.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

from . import migrate_data
from .detect import KNOWN_MCUS
from .host import HostConnectionError
from .progress import Progress, JournalError
from .restore_snapshot import Snapshot, InvalidSnapshot
from .write_safety import require_lab_host

SANDBOX = "/root/q2_migration_backup"
LEGACY_HOME = "/home/mks"
MODERN_HOME = "/home/qidi"

# Target MCU states (identify-proven, see migration.py EVIDENCE).
MCU_TARGETS = {
    "mainboard": "1.0.4",   # KLP_MCU_MAIN_V2_1.0.4 (QD_Q2_MCU)
    "toolhead": "1.0.5",    # KLP_MCU_THR_V2_1.0.5 (QD_Q2_THR)
    "box": "1.1.3",         # KLP_MCU_MKS_V2_1.1.3 — byte-identical, never flashed
}
MCU_BASELINE = {
    "mainboard": "1.0.9",   # QIDI_MAIN_V2 1.0.9 (02.01.01.09)
    "toolhead": "02.02.01.08",
    "box": "1.1.3",
}

STEP_ORDER = (
    "preflight", "stage_services", "backup_structure", "structure_swap",
    "install_legacy_tree", "package_switch", "services_legacy",
    "users_privileges", "data_conversion", "mcu_flash", "mcu_detect",
    "validate",
)
# 'cleanup' was moved OUT of the automatic run: the sandbox under
# /root/q2_migration_backup is the last restore point that needs no
# service port, so it is only consumed by the separate finalize() step
# after the user's device acceptance.

# Modern MCU rollback references for the return path: if the structure is
# rolled back while an MCU already carries legacy firmware, that MCU MUST be
# re-flashed to its modern version — a modern system with a legacy MCU
# protocol is exactly the Issue #27 divergence class ("MCU Protocol error").
MODERN_MCU_TARGETS = {
    "mainboard": ("02.01.01.09", "QD_Q2_MCU_02.01.01.09_20260303.bin",
                  "c31c4c7d0980e73acdd675e6954218ceb473c2ec48499bcbe5c6d4bb78e7f62f"),
    "toolhead": ("02.02.01.08", "QD_Q2_THR_02.02.01.08_20260303.bin",
                 "1d34b4b0142f2a2047f08c2fae59d827bcee0adbd1563b4bd1de311dff8b2d62"),
}

# Return paths per flash intermediate state (shown in plan --dry-run):
# which state exists, whether returning to the modern system is possible,
# and what that return requires.
RETURN_PATHS = {
    "before_mcu_flash": {
        "state": "moderne Struktur unangetastet (Sandbox aktiv)",
        "return": "restore_modern() — vollständige Rückkehr, keine MCU-Aktion",
    },
    "mainboard_legacy_only": {
        "state": "Mainboard 1.0.4, Toolhead noch 02.02.01.08",
        "return": ("FORTSETZEN empfohlen: Wiederaufnahme flashed nur den "
                   "Toolhead. Rückkehr zum modernen Zustand: restore_modern() "
                   "+ Mainboard-Re-Flash auf 02.01.01.09 "
                   "(QD_Q2_MCU_02.01.01.09_20260303.bin, c31c4c7d…62f) — "
                   "sonst Issue-#27-Divergenz (MCU Protocol error)"),
    },
    "both_legacy": {
        "state": "Mainboard 1.0.4 + Toolhead 1.0.5 — kompletter 1.1.1-Stand",
        "return": ("Rückkehr nur durch erneute Vorwärts-Migration mit dem "
                   "01.01.02.04-Paket (SOC-Deb + QD_Q2_MCU_02.01.01.09 + "
                   "QD_Q2_THR_02.02.01.08) oder RKFW-Recovery; "
                   "restore_modern() dreht nur die Struktur um und "
                   "re-flasht dabei beide MCUs auf die modernen Versionen"),
    },
    "after_finalize": {
        "state": "1.1.1 abgenommen, Sandbox entfernt",
        "return": ("RKFW-Recovery-Image (Gehäuse, Notfallverfahren) — "
                   "separate Entscheidung"),
    },
}

LEGACY_UNITS = ("makerbase-client", "klipper", "klipper-mcu", "moonraker",
                "crowsnest", "QIDILink-client")
MODERN_DISABLED_MASKED = ("qidi-client", "qidi-tuning")
SERVICES_TO_STOP = ("klipper", "moonraker", "qidi-client", "algo_app",
                    "qidi-tuning", "nginx", "makerbase-mac", "makerbase-wlan0")


class DiagnosticHalt(RuntimeError):
    """The run stops for diagnosis; the state is recorded, never guessed."""


class SimulatedFlasher:
    """Models the three MCUs. Flashing never touches a bootloader."""

    def __init__(self, state: dict | None = None, flash_result: str = "ok"):
        self.state = dict(state or {
            "mainboard": {"usb_name": "QIDI_MAIN_V2", "version": MCU_BASELINE["mainboard"],
                          "serial_hex": "570932373534350F35353635"},
            "toolhead": {"version": MCU_BASELINE["toolhead"]},
            "box": {"usb_name": "QIDI_BOX_V2", "version": MCU_BASELINE["box"],
                    "serial_hex": "510048001251353035323638"},
        })
        self.flash_result = flash_result
        self.flash_log: list[tuple] = []
        self.bootloader_writes = 0

    def version(self, role: str) -> str:
        return self.state[role]["version"]

    def flash(self, role: str, expected_sha256: str,
              target_version: str | None = None) -> dict:
        """Flash the application image; result 'ok' or 'unclear'.

        target_version defaults to the legacy MCU_TARGETS entry; the return
        path uses it to model the modern rollback flash (02.01.01.09 /
        02.02.01.08). An 'unclear' result still applies the new firmware
        (the realistic case the resume logic must handle: the write
        happened, the report did not come back).
        """
        self.flash_log.append((role, expected_sha256))
        self.state[role]["version"] = target_version or MCU_TARGETS[role]
        return {"status": self.flash_result, "role": role}

    def serial_listing(self) -> list:
        lines = []
        for role in ("mainboard", "box"):
            info = self.state[role]
            lines.append(f"usb-Klipper_{info['usb_name']}_{info['version']}_"
                         f"{info['serial_hex']}-if00")
        return lines


class MigrationEngine:
    def __init__(self, host, flasher, progress: Progress, refs: dict, *,
                 expected_firmware: str = "01.01.02.04",
                 expected_layout: str = "q2_112"):
        require_lab_host(host)
        self.host = host
        self.flasher = flasher
        self.progress = progress
        # refs: legacy_tree (dir), units_dir, env_dir, legacy_config_dir,
        # sudoers (file), database (file), firmware_mainboard,
        # firmware_toolhead (+ their expected sha256 values).
        self.refs = dict(refs)
        self.expected_firmware = expected_firmware
        self.expected_layout = expected_layout
        self.report: list[str] = []

    # ------------------------------------------------------------------ run
    def run(self, until: str | None = None) -> dict:
        require_lab_host(self.host)
        try:
            with self._target_session():
                return self._run_locked(until)
        except JournalError as exc:
            return {"status": "diagnostic-halt", "reason": str(exc), "report": []}

    def _target_session(self):
        paths, _ = self._recovery_scope()
        # Parents captured for metadata are also recovery writes. Keep the
        # journal outside all conventional mutable target subtrees.
        return self.progress.target_session(self.host.root,
            set(paths) | {"/home", "/etc", "/usr", "/var", "/root", SANDBOX})

    def _run_locked(self, until: str | None = None) -> dict:
        require_lab_host(self.host)
        self.report = []
        if self.progress.is_done("restored"):
            return {"status": "diagnostic-halt", "reason": "restored history is not a new migration", "report": self.report}
        try:
            if self.progress.is_done("finalized"):
                raise DiagnosticHalt("finalized history is not a new migration")
            from .resume_checks import revalidate
            revalidate(self)
        except DiagnosticHalt as exc:
            return {"status": "diagnostic-halt", "reason": str(exc), "report": self.report}
        halted = None
        for step in STEP_ORDER:
            if until is not None and step == until and not self.progress.is_done(step):
                self.report.append(f"INTERRUPTED BEFORE {step}")
                return {"status": "interrupted", "interrupted_before": step,
                        "report": self.report}
            if self.progress.is_done(step):
                self.report.append(f"skip {step} (already done)")
                continue
            try:
                if step not in ("preflight", "stage_services"):
                    try:
                        Snapshot(self.host, SANDBOX, self.progress).load()
                    except InvalidSnapshot as exc:
                        raise DiagnosticHalt(str(exc)) from exc
                getattr(self, f"_step_{step}")()
            except DiagnosticHalt as halt_error:
                halted = halt_error
                break
            except HostConnectionError as lost:
                # The transport broke mid-step; the step stays NOT done, so
                # a fresh run after reconnection resumes idempotently.
                return {"status": "connection-lost",
                        "reason": str(lost), "report": self.report}
            self.progress.done(step)
            self.report.append(f"done {step}")
        if halted is not None:
            return {"status": "diagnostic-halt", "reason": str(halted),
                    "report": self.report}
        return {"status": "complete", "report": self.report}

    # ------------------------------------------------------------- finalize
    def finalize(self) -> dict:
        require_lab_host(self.host)
        with self._target_session():
            return self._finalize_locked()

    def _finalize_locked(self) -> dict:
        """Separate completion AFTER the user's device acceptance.

        Consumes the sandbox — the last restore point that needs no service
        port. Requires the migration itself to be complete; from here on the
        only return path is the RKFW recovery image.
        """
        require_lab_host(self.host)
        self.report = []
        if self.progress.is_done("restored"):
            raise RuntimeError("finalize: restored baseline must not be consumed")
        if not all(self.progress.is_done(step) for step in STEP_ORDER):
            raise RuntimeError("finalize: migration is not complete "
                               "(run q2m run first)")
        from . import acceptance
        accepted = acceptance.validate(self)
        intent = {"binding": self.progress.binding,
                  "snapshot": self.progress.data["snapshot"],
                  "acceptance_digest": accepted["digest"], "operation": "remove-sandbox"}
        existing = self.progress.data['intents'].get('finalization')
        if existing is not None and existing != intent:
            raise DiagnosticHalt("finalize: foreign finalization intent")
        # lexists also rejects a reappearing dangling link/foreign directory.
        import os
        present = os.path.lexists(self.host.abs(SANDBOX))
        if self.progress.is_done("finalized"):
            if existing != intent or present:
                raise DiagnosticHalt("finalize: invalid done record or sandbox reappeared")
            return {"status": "already-finalized", "report": self.report}
        if present:
            # Never repeat a destructive operation after an ambiguous ACK.
            if existing is not None:
                raise DiagnosticHalt("finalize: sandbox remains after intent; diagnosis required")
            acceptance.backup(self)
            self.progress.intent('finalization', intent)  # fsync BEFORE remove
            self.host.remove(SANDBOX)
            if os.path.lexists(self.host.abs(SANDBOX)):
                raise DiagnosticHalt("finalize: sandbox removal incomplete")
        elif existing != intent:
            raise DiagnosticHalt("finalize: missing sandbox without owned intent")
        self.progress.done("finalized")
        return {"status": "finalized", "report": self.report}

    def record_installer_session(self, session):
        require_lab_host(self.host)
        with self._target_session():
            from .acceptance import record_session
            return record_session(self, session)

    def acceptance_candidate(self):
        require_lab_host(self.host)
        with self._target_session():
            from .acceptance import candidate
            return candidate(self)

    def record_acceptance(self, evidence, *, approve=False):
        require_lab_host(self.host)
        with self._target_session():
            from .acceptance import record
            return record(self, evidence, approve)

    # ------------------------------------------------------------- steps
    def _step_preflight(self):
        # Accepts the clean modern start state or any consistent in-progress
        # state (resume): the ISO version lives in the sandbox once the
        # structure backup has run. Anything inconsistent halts for diagnosis.
        host = self.host
        sandboxed = host.exists(f"{SANDBOX}/qidi")
        if sandboxed:
            iso_path = f"{SANDBOX}/qidi/iso_version.txt"
            if not host.exists(LEGACY_HOME):
                raise DiagnosticHalt("preflight: neither /home/mks nor a "
                                     "sandboxed modern tree — inconsistent state")
        else:
            iso_path = f"{MODERN_HOME}/iso_version.txt"
            if not host.is_symlink(LEGACY_HOME):
                raise DiagnosticHalt(f"preflight: {LEGACY_HOME} is not a symlink")
            if host.readlink(LEGACY_HOME) != MODERN_HOME:
                raise DiagnosticHalt(f"preflight: {LEGACY_HOME} -> "
                                     f"{host.readlink(LEGACY_HOME)} unexpected")
            if not host.is_dir(MODERN_HOME):
                raise DiagnosticHalt(f"preflight: {MODERN_HOME} is not a real "
                                     "directory")
        iso = host.read_text(iso_path)
        if self.expected_firmware not in iso:
            raise DiagnosticHalt(f"preflight: firmware {self.expected_firmware} "
                                 f"not found in iso_version.txt")
        self._verify_firmware_images()

    def _verify_firmware_images(self):
        for key in ("firmware_mainboard", "firmware_toolhead"):
            path, expected_hash = self.refs[key]
            try:
                digest = hashlib.sha256(Path(path).read_bytes()).hexdigest()
            except OSError as exc:
                raise DiagnosticHalt(f"preflight: {key} unavailable") from exc
            if digest != expected_hash:
                raise DiagnosticHalt(f"preflight: {key} hash mismatch")

    def _recovery_scope(self):
        units = {name + ".service" for name in set(LEGACY_UNITS + MODERN_DISABLED_MASKED + SERVICES_TO_STOP)}
        units.update(p.name for p in Path(self.refs["units_dir"]).glob("*.service"))
        paths = {"/home/qidi": True, "/home/mks": True,
                 "/etc/sudoers": True, "/etc/passwd": True, "/etc/group": True,
                 "/var/lib/q2m/package-state.json": True}
        for unit in units:
            paths["/etc/systemd/system/" + unit] = True
        base = Path(self.host.abs("/etc/systemd/system"))
        if base.exists():
            for path in base.rglob("*"):
                if path.name in units:
                    paths["/" + str(path.relative_to(self.host.root))] = True
        comp = self.refs.get("factory_complement")
        if comp:
            for path in Path(comp).rglob("*"):
                dest = "/" + str(path.relative_to(comp))
                paths[dest] = not path.is_dir() or path.is_symlink()
        return paths, units

    @staticmethod
    def _canonical_version(role, version):
        # Only the exact aliases documented by detect.KNOWN_MCUS; no string
        # wildcard can turn an unknown identity/version into a target.
        known = KNOWN_MCUS[role]
        if isinstance(version, str) and version in (known["expected_fw"], known["usb_version"]):
            return known["expected_fw"]
        return version

    def _identified_versions(self):
        try:
            return {role: self.flasher.version(role) for role in MCU_BASELINE}
        except Exception as exc:
            raise DiagnosticHalt("MCU Identify unavailable: " + str(exc)) from exc

    def _verify_mcu_baseline(self, baseline, allow_legacy=False):
        actual = self._identified_versions()
        for role in MCU_BASELINE:
            expected = self._canonical_version(role, baseline[role])
            if expected != KNOWN_MCUS[role]["expected_fw"]:
                raise DiagnosticHalt("unqualified MCU baseline: " + role + " " + str(baseline[role]))
            current = self._canonical_version(role, actual[role])
            if current != expected and not (allow_legacy and role != "box" and actual[role] == MCU_TARGETS[role]):
                raise DiagnosticHalt("MCU state mismatch: " + role + " " + str(actual[role]))
        return actual

    def _flash_modern_image(self, role):
        version, filename, digest = MODERN_MCU_TARGETS[role]
        if type(self.flasher) is SimulatedFlasher:
            # Exact, explicit laboratory model only. This never qualifies a
            # byte/hardware adapter and cannot open the production gate.
            return self.flasher.flash(role, digest, target_version=version)
        flash_image = getattr(self.flasher, "flash_image", None)
        directory = self.refs.get("modern_firmware_dir")
        if not callable(flash_image) or not directory:
            raise DiagnosticHalt("unqualified MCU adapter or missing modern_firmware_dir")
        path = Path(directory) / filename
        try:
            image = path.read_bytes()
        except OSError as exc:
            raise DiagnosticHalt("modern firmware unavailable: " + str(path)) from exc
        if hashlib.sha256(image).hexdigest() != digest:
            raise DiagnosticHalt("modern firmware hash mismatch: " + str(path))
        # Pass the exact validated immutable bytes, not a path that can change
        # between validation and execution. Hardware implementations remain
        # absent/unqualified; the engine's boundary is testable without one.
        return flash_image(role, image, expected_sha256=digest, target_version=version)

    def _rollback_mcus(self, baseline):
        self._verify_mcu_baseline(baseline, allow_legacy=True)
        rolled_back = []
        for role in ("mainboard", "toolhead"):
            actual = self._verify_mcu_baseline(baseline, allow_legacy=True)
            if self._canonical_version(role, actual[role]) == self._canonical_version(role, baseline[role]):
                continue
            version, filename, digest = MODERN_MCU_TARGETS[role]
            error = None
            try:
                result = self._flash_modern_image(role)
            except Exception as exc:
                error = exc
                result = {"status": "exception"}
            # Always Identify independently, even on failed/unclear/timeout/
            # response loss. A result dictionary is never evidence of bytes.
            after = self._identified_versions()
            if self._canonical_version(role, after[role]) != self._canonical_version(role, baseline[role]):
                raise DiagnosticHalt(f"MCU rollback {role}: {result!r}; Identify {after[role]!r}; {error!r}")
            if not isinstance(result, dict) or result.get("status") != "ok":
                self.report.append(f"{role}: flash response {result!r}; independently identified baseline")
            rolled_back.append(f"{role}->{version}")
        self._verify_mcu_baseline(baseline)
        if rolled_back:
            self.report.append("MCU rollback: " + ", ".join(rolled_back))

    def _step_stage_services(self):
        paths, units = self._recovery_scope()
        services = {unit: {"active": self.host.service_active(unit),
                           "enabled": self.host.service_enabled(unit)} for unit in sorted(units)}
        try:
            actual = self._identified_versions()
            if not Path(self.host.abs(SANDBOX)).exists():
                self._verify_mcu_baseline(actual)
            Snapshot(self.host, SANDBOX, self.progress).create(paths.items(), services, actual)
        except InvalidSnapshot as exc:
            raise DiagnosticHalt(str(exc)) from exc
        for service in SERVICES_TO_STOP:
            self.host.systemctl("stop", service)

    def _operation_intent(self, key, operation, *, required=False):
        expected = {"binding": self.progress.binding,
                    "snapshot": self.progress.data["snapshot"],
                    "operation": operation}
        if required and key not in self.progress.data["intents"]:
            raise DiagnosticHalt(key + ": missing durable operation intent")
        if self.progress.intent(key, expected) != expected:
            raise DiagnosticHalt(key + ": foreign operation intent")

    def _verify_modern_backup_tree(self, path):
        """Compare exact baseline contents, not rename/read-sensitive times.

        LocalHost only: never follow directory symlinks when enumerating.
        The baseline's /home/mks alias is NOT part of the moved modern tree.
        """
        import base64
        import os
        import stat
        try:
            data = Snapshot(self.host, SANDBOX, self.progress).load()
            expected = {p[len(MODERN_HOME):]: node
                        for p, node in data["nodes"].items()
                        if p == MODERN_HOME or p.startswith(MODERN_HOME + "/")}
            if not expected or expected.get("", {}).get("kind") != "dir":
                raise InvalidSnapshot("modern tree missing from baseline")
            root = Path(self.host.abs(path))
            actual = set()
            def visit(target, relative):
                actual.add(relative)
                node = expected.get(relative)
                if node is None:
                    raise InvalidSnapshot("unexpected modern tree node: " + relative)
                info = target.lstat()
                if (stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid) != (
                        node["mode"], node["uid"], node["gid"]):
                    raise InvalidSnapshot("modern tree metadata mismatch: " + relative)
                kind = node["kind"]
                if stat.S_ISLNK(info.st_mode):
                    valid = kind == "link" and os.readlink(target) == node["target"]
                elif stat.S_ISDIR(info.st_mode):
                    valid = kind == "dir"
                    if valid:
                        for child in target.iterdir():
                            visit(child, relative + "/" + child.name)
                else:
                    valid = (kind == "file" and stat.S_ISREG(info.st_mode)
                             and target.read_bytes() == base64.b64decode(node["bytes"]))
                if not valid:
                    raise InvalidSnapshot("modern tree type/bytes mismatch: " + relative)
            visit(root, "")
            if actual != set(expected):
                raise InvalidSnapshot("modern tree baseline nodes missing")
        except (InvalidSnapshot, OSError, KeyError, TypeError, ValueError) as exc:
            raise DiagnosticHalt("modern backup validation: " + str(exc)) from exc

    def _step_backup_structure(self):
        destination = f"{SANDBOX}/qidi"
        source_exists = self.host.exists(MODERN_HOME)
        destination_exists = self.host.exists(destination)
        if source_exists == destination_exists:
            raise DiagnosticHalt("backup_structure: both or neither modern trees exist")
        self._verify_modern_backup_tree(MODERN_HOME if source_exists else destination)
        operation = {"move": [MODERN_HOME, destination]}
        self._operation_intent("backup_structure", operation,
                               required=destination_exists)
        if source_exists:
            self.host.move(MODERN_HOME, destination)
        if self.host.exists(MODERN_HOME):
            raise DiagnosticHalt("backup_structure: modern source remains after move")
        self._verify_modern_backup_tree(destination)
        self.report.append("modern tree moved to sandbox (restore point active)")

    def _step_structure_swap(self):
        host = self.host
        self._verify_modern_backup_tree(f"{SANDBOX}/qidi")
        if host.exists(MODERN_HOME):
            raise DiagnosticHalt("structure_swap: modern source unexpectedly present")
        operation = {"source": LEGACY_HOME, "link_target": MODERN_HOME}
        started = "structure_swap" in self.progress.data["intents"]
        expected_link = host.is_symlink(LEGACY_HOME) and host.readlink(LEGACY_HOME) == MODERN_HOME
        if not started and not expected_link:
            raise DiagnosticHalt("structure_swap: expected source symlink unavailable")
        self._operation_intent("structure_swap", operation)
        if host.is_symlink(LEGACY_HOME):
            if not expected_link or "structure_swap.mkdir" in self.progress.data["intents"]:
                raise DiagnosticHalt("structure_swap: unexpected source symlink")
            self._operation_intent("structure_swap.remove", {"remove_link": LEGACY_HOME})
            host.remove(LEGACY_HOME)
            if host.exists(LEGACY_HOME):
                raise DiagnosticHalt("structure_swap: source link remains after remove")
        self._operation_intent("structure_swap.remove", {"remove_link": LEGACY_HOME}, required=True)
        if host.exists(LEGACY_HOME):
            # A remove intent alone cannot establish ownership of a directory.
            self._operation_intent("structure_swap.mkdir", {"mkdir": LEGACY_HOME}, required=True)
        else:
            self._operation_intent("structure_swap.mkdir", {"mkdir": LEGACY_HOME})
            host.mkdir(LEGACY_HOME)
        if not host.is_dir(LEGACY_HOME) or host.listdir(LEGACY_HOME):
            raise DiagnosticHalt("structure_swap: own empty real directory unavailable")
        self.report.append("/home/mks is now a real directory")

    def _step_install_legacy_tree(self):
        tree = self.refs["legacy_tree"]
        self.host.copy_tree(tree, LEGACY_HOME)
        complement = self.refs.get("factory_complement")
        if complement:
            # The 1.1.1 deb tree is not self-contained for /home/mks: it
            # ships neither the venv binaries (klippy-env/bin, moonraker-env),
            # nor crowsnest, /usr/local/bin/klipper_mcu or the QIDILink
            # client — those are factory-preserved components taken from
            # the verified recovery image. The complement mirrors the root
            # layout (home/, usr/, root/) and merges into it.
            self.host.copy_tree(complement, "/")
            self.report.append("factory complement installed "
                               "(venv binaries, crowsnest, klipper_mcu, QIDILink)")

    def _step_package_switch(self):
        uid, gid = self._legacy_identity()
        self.host.remove_package("qd-q2-system")
        self.host.install_package("qidi-q2-system", "1.1.1")
        # Reproduce only the scoped package postinst ownership effects.
        for rel in ("printer_data/config", "printer_data/systemd", "QD_Q2",
                    "klipper/klippy", "moonraker/moonraker", "fluidd",
                    "mcu_update.sh", "mcu_update_THR.sh", "mcu_update_BOX.sh"):
            path = f"{LEGACY_HOME}/{rel}"
            if self.host.exists(path):
                self._apply_owner(path, uid, gid, recursive=True)
        self.report.append("package state: qd-q2-system removed, "
                           "qidi-q2-system 1.1.1 installed")

    def _step_services_legacy(self):
        host = self.host
        units_dir = Path(self.refs["units_dir"])
        for unit_file in units_dir.glob("*.service"):
            host.write_file(f"/etc/systemd/system/{unit_file.name}",
                            unit_file.read_bytes())
        env_dir = Path(self.refs["env_dir"])
        target_env = f"{LEGACY_HOME}/printer_data/systemd"
        for env_file in env_dir.glob("*.env"):
            host.write_file(f"{target_env}/{env_file.name}",
                            env_file.read_bytes())
        host.systemctl("daemon-reload")
        for service in LEGACY_UNITS:
            host.systemctl("enable", service)
        for service in MODERN_DISABLED_MASKED:
            host.systemctl("disable", service)
            host.systemctl("mask", service)
        # the 1.1.1 deb postinst enables algo_app; qidi-client replaced the
        # legacy UI stack, which is now makerbase-client again.
        if self.host.exists("/etc/systemd/system/algo_app.service"):
            self.host.systemctl("enable", "algo_app")

    def _legacy_identity(self):
        """Resolve target identities, never the workstation's NSS database."""
        host = self.host

        def entry(lines, name, size):
            matches = [line.split(":") for line in lines if line.split(":", 1)[0] == name]
            if len(matches) != 1 or len(matches[0]) != size:
                raise ValueError(f"missing, ambiguous or malformed target entry: {name}")
            return matches[0]

        def number(text):
            if not (text.isascii() and text.isdecimal() and 0 < int(text) < 2**32 - 1):
                raise ValueError(f"invalid non-root target ID: {text!r}")
            return int(text)

        try:
            passwd = host.read_text("/etc/passwd").splitlines()
            groups = host.read_text("/etc/group").splitlines()
            mks = entry(passwd, "mks", 7)
            uid, primary_gid = map(number, mks[2:4])
            if mks[5] != LEGACY_HOME:
                raise ValueError("unexpected mks home")
            gid = number(entry(groups, "netdev", 4)[2])
            for name in ("tty", "dialout", "video", "netdev"):
                group = entry(groups, name, 4)
                if primary_gid != number(group[2]) and "mks" not in group[3].split(","):
                    raise ValueError(f"mks is not a member of {name}")
            if not any(len(line.split(":")) == 4 and
                       line.split(":")[2].lstrip("0") == str(primary_gid) for line in groups):
                raise ValueError("mks primary group unresolved")
            # systemd supplies this unit-specific group, not global membership.
            number(entry(groups, "moonraker-admin", 4)[2])
            return uid, gid
        except (OSError, ValueError) as exc:
            raise DiagnosticHalt(f"users_privileges: {exc}") from exc

    def _apply_owner(self, path, uid, gid, **options):
        try:
            self.host.set_owner(path, uid, gid, **options)
        except OSError as exc:
            raise DiagnosticHalt(f"ownership update failed for {path}: {exc}") from exc

    def _step_users_privileges(self):
        self._legacy_identity()
        sudoers = self.host.read_text("/etc/sudoers") if self.host.exists("/etc/sudoers") else ""
        if "mks ALL=(ALL:ALL) ALL" not in sudoers:
            legacy = Path(self.refs["sudoers"]).read_text()
            host_sudoers = legacy if not sudoers else (
                sudoers.rstrip() + "\nmks ALL=(ALL:ALL) ALL\n")
            self.host.write_file("/etc/sudoers", host_sudoers)
            self.report.append("mks sudo privilege restored (legacy reference)")

    def _data_paths(self, config_names, database_names):
        base = f"{LEGACY_HOME}/printer_data"
        for name in ("config", "database", "logs", "comms"):
            yield f"{base}/{name}", False
        for folder, names in (("config", config_names), ("database", database_names)):
            for name in names:
                yield f"{base}/{folder}/{name}", False
        yield f"{base}/gcodes", True

    def _step_data_conversion(self):
        host = self.host
        uid, gid = self._legacy_identity()
        modern_data = f"{SANDBOX}/qidi/printer_data"
        legacy_config = Path(self.refs["legacy_config_dir"])
        base = f"{LEGACY_HOME}/printer_data"
        try:
            if not all(host.is_dir(path) for path in (LEGACY_HOME, base)):
                raise OSError("missing or unsafe printer_data ancestors")
            plan = migrate_data.convert(modern_data, legacy_config)
            database = Path(self.refs["database"])
            sources = (sorted(p for p in database.iterdir() if p.is_file()
                              and p.name != "factory-saved_variables.cfg")
                       if database.is_dir() else [database])
            paths = tuple(self._data_paths(plan["config"], [p.name for p in sources]))
            for folder in ("config", "database", "gcodes", "logs", "comms"):
                path = f"{base}/{folder}"
                if host.exists(path) and not host.is_dir(path):
                    raise OSError(f"unsafe directory: {path}")
                host.mkdir(path)
            for path, recursive in paths:
                if not recursive and host.exists(path):
                    # Reject aliases before write_file can dereference them.
                    from stat import S_ISDIR, S_ISREG
                    info = Path(host.abs(path)).lstat()
                    if not (S_ISDIR(info.st_mode) or
                            (S_ISREG(info.st_mode) and info.st_nlink == 1)):
                        raise OSError(f"unsafe data destination: {path}")
            for name, data in plan["config"].items():
                host.write_file(f"{base}/config/{name}", data)
            for item in sources:
                host.write_file(f"{base}/database/{item.name}", item.read_bytes())
            host.copy_within(f"{modern_data}/gcodes", f"{base}/gcodes")
            for path, recursive in paths:
                self._apply_owner(path, uid, gid, recursive=recursive, writable=True)
        except OSError as exc:
            raise DiagnosticHalt(f"data_conversion: {exc}") from exc
        self.report.append(f"data: {len(plan['config'])} legacy config files, "
                           "legacy defaults + database, "
                           f"{len(plan['gcodes_preserved'])} gcodes preserved")

    def _step_mcu_flash(self):
        # Check ALL identities before the first write, including the never-flashed box.
        baseline = Snapshot(self.host, SANDBOX, self.progress).load()["mcus"]
        self._verify_mcu_baseline(baseline, allow_legacy=True)
        for role, firmware_key in (("mainboard", "firmware_mainboard"),
                                   ("toolhead", "firmware_toolhead")):
            actual = self._verify_mcu_baseline(baseline, allow_legacy=True)
            target = MCU_TARGETS[role]
            path, expected_hash = self.refs[firmware_key]
            key = "mcu_flash." + role
            operation = {"role": role, "baseline": baseline[role],
                         "target": target, "sha256": expected_hash}
            self._operation_intent(key, operation, required=actual[role] == target)
            if actual[role] == target:
                self._operation_intent(key + ".identified", {"role": role, "target": target})
                self.report.append(f"{role}: already at target {target} (verified on resume, no re-flash)")
                continue
            if key + ".identified" in self.progress.data["intents"]:
                raise DiagnosticHalt("MCU drift after confirmed flash: " + role)
            try:
                image = Path(path).read_bytes()
            except OSError as exc:
                raise DiagnosticHalt("mcu_flash: firmware unavailable: " + role) from exc
            if hashlib.sha256(image).hexdigest() != expected_hash:
                raise DiagnosticHalt("mcu_flash: firmware hash mismatch: " + role)
            error = None
            try:
                if type(self.flasher) is SimulatedFlasher:
                    result = self.flasher.flash(role, expected_hash)
                else:
                    flash_image = getattr(self.flasher, "flash_image", None)
                    if not callable(flash_image):
                        raise DiagnosticHalt("unqualified MCU adapter: missing flash_image")
                    result = flash_image(role, image, expected_sha256=expected_hash, target_version=target)
            except Exception as exc:
                error, result = exc, {"status": "exception"}
            after = self._identified_versions()
            if after[role] != target:
                raise DiagnosticHalt(f"mcu_flash: {role} Identify {after[role]!r}; {result!r}; {error!r}")
            self._operation_intent(key + ".identified", {"role": role, "target": target})
            # Keep ambiguity explicit, but persist independently observed state.
            # A fresh adapter must Identify the same target, never reset baseline.
            if not isinstance(result, dict) or result.get("status") != "ok":
                raise DiagnosticHalt(f"mcu_flash: {role} flash result unclear {result!r}; {error!r}; target independently identified")
            self.report.append(f"{role}: flashed to {target}")
        actual = self._identified_versions()
        if any(actual[role] != target for role, target in MCU_TARGETS.items()):
            raise DiagnosticHalt("mcu_flash: MCU target state mismatch")

    def _step_mcu_detect(self):
        serial = migrate_data.detect_mainboard_serial(self.flasher.serial_listing())
        if serial is None:
            raise DiagnosticHalt("mcu_detect: mainboard serial not detected")
        self.host.write_file(f"{LEGACY_HOME}/printer_data/config/MCU_ID.cfg",
                             migrate_data.generate_mcu_id_cfg(serial))
        self.report.append(f"MCU_ID.cfg generated from detection: {serial}")

    def _step_validate(self):
        self._validate_state()

    # ---------------------------------------------------------- validation
    def _validate_state(self):
        try:
            self._validate_state_checked()
        except (OSError, KeyError, TypeError, ValueError, TimeoutError) as exc:
            raise DiagnosticHalt("validate: unavailable state: " + str(exc)) from exc

    def _validate_state_checked(self):
        host = self.host
        problems = []
        if host.is_symlink(LEGACY_HOME) or not host.is_dir(LEGACY_HOME):
            problems.append("/home/mks is not a real directory")
        if host.exists(MODERN_HOME):
            problems.append("/home/qidi still exists")
        for unit in LEGACY_UNITS:
            if not host.exists(f"/etc/systemd/system/{unit}.service"):
                problems.append(f"unit {unit}.service missing")
            elif host.service_enabled(unit) != "enabled":
                problems.append(f"unit {unit} not enabled")
        for unit in MODERN_DISABLED_MASKED:
            state = host.service_enabled(unit)
            if state != "masked":
                problems.append(f"{unit} not masked ({state})")
        for env in ("klipper.env", "moonraker.env"):
            if not host.exists(f"{LEGACY_HOME}/printer_data/systemd/{env}"):
                problems.append(f"EnvironmentFile {env} missing")
        # ExecStart/EnvironmentFile resolution (path-level proof)
        for unit in ("klipper", "moonraker", "makerbase-client"):
            content = host.read_text(f"/etc/systemd/system/{unit}.service")
            for line in content.splitlines():
                if line.startswith(("ExecStart=", "EnvironmentFile=", "WorkingDirectory=")):
                    value = line.split("=", 1)[1].strip().strip("$")
                    value = value.split()[0]
                    if value.startswith("/") and not host.exists(value):
                        problems.append(f"{unit}: {line.split('=')[0]} "
                                        f"target missing: {value}")
        if host.package_version("qidi-q2-system") != "1.1.1":
            problems.append("package qidi-q2-system not at 1.1.1")
        if host.package_version("qd-q2-system") is not None:
            problems.append("package qd-q2-system still registered")
        variables = host.read_text(f"{LEGACY_HOME}/printer_data/config/"
                                    "saved_variables.cfg")
        if migrate_data.last_load_slot(variables) != "slot-1":
            problems.append("saved_variables not at legacy defaults "
                            "(last_load_slot != slot-1)")
        reference_defaults = Path(self.refs["legacy_config_dir"],
                                  "saved_variables.cfg.bak").read_bytes()
        if host.read_file(f"{LEGACY_HOME}/printer_data/config/"
                          "saved_variables.cfg") != reference_defaults:
            problems.append("saved_variables differ from legacy defaults")
        mcu_id = host.read_text(f"{LEGACY_HOME}/printer_data/config/MCU_ID.cfg")
        if "QIDI_MAIN_V2_1.0.4" not in mcu_id:
            problems.append("MCU_ID.cfg not generated from detected 1.0.4 serial")
        actual = self._identified_versions()
        if any(actual[role] != target for role, target in MCU_TARGETS.items()):
            problems.append("MCUs not at target versions")
        # Adapter-neutral evidence is the engine-owned, target/snapshot-bound
        # application-flash intent plus independent Identify, not simulator
        # attributes. There is deliberately no box/bootloader dispatch API.
        intents = self.progress.data["intents"]
        allowed = {"mcu_flash." + role + suffix
                   for role in ("mainboard", "toolhead")
                   for suffix in ("", ".identified")}
        if {key for key in intents if key.startswith("mcu_flash.")} != allowed:
            problems.append("MCU flash intents missing or outside application role allowlist")
        for role in ("mainboard", "toolhead"):
            key = "mcu_flash." + role
            record = intents.get(key, {})
            if not isinstance(record, dict) or not isinstance(record.get("operation"), dict):
                problems.append("malformed MCU flash intent: " + role)
                continue
            baseline = record.get("operation", {}).get("baseline")
            if self._canonical_version(role, baseline) != KNOWN_MCUS[role]["expected_fw"]:
                problems.append("unqualified flash intent baseline: " + role)
            expected = {"binding": self.progress.binding,
                        "snapshot": self.progress.data["snapshot"],
                        "operation": {"role": role, "baseline": baseline,
                                      "target": MCU_TARGETS[role],
                                      "sha256": self.refs["firmware_" + role][1]}}
            identified = {"binding": self.progress.binding,
                          "snapshot": self.progress.data["snapshot"],
                          "operation": {"role": role, "target": MCU_TARGETS[role]}}
            if record != expected or intents.get(key + ".identified") != identified:
                problems.append("MCU flash intent/Identify binding mismatch: " + role)
        # Extra assertions for the exact laboratory simulator only; absence of
        # these fields on a byte adapter is neither a failure nor safety proof.
        if type(self.flasher) is SimulatedFlasher:
            if any(role not in ("mainboard", "toolhead") for role, _ in self.flasher.flash_log):
                problems.append("box/unknown role was flashed")
            if self.flasher.bootloader_writes:
                problems.append("bootloader was written")
        if problems:
            raise DiagnosticHalt("validate: " + "; ".join(problems))

    # ------------------------------------------------------------- restore
    def restore_modern(self, *, require_unflashed: bool = False) -> bool:
        require_lab_host(self.host)
        with self._target_session():
            return self._restore_modern_locked(require_unflashed=require_unflashed)

    def _restore_modern_locked(self, *, require_unflashed: bool = False) -> bool:
        """Undo the migration using the sandbox — possible until finalize().

        If an MCU already carries legacy firmware it is re-flashed to its
        modern version (MODERN_MCU_TARGETS): a restored modern system with a
        legacy MCU protocol is exactly the Issue #27 divergence class, so a
        structure-only rollback would leave the printer unusable.
        """
        require_lab_host(self.host)
        # A journal is only a conservative veto, NEVER an Identify source.
        # CLI's newly reset model cannot prove which MCU writes were applied,
        # including response loss before a flash/Identify done record exists.
        if require_unflashed and (self.progress.is_done("mcu_flash") or any(
                key.startswith("mcu_flash.") for key in self.progress.data["intents"])):
            raise DiagnosticHalt("restore: reset LAB simulator is not independent device-state evidence after flash; "
                                 "a continuously maintained LAB adapter is required")
        if self.progress.is_done("finalized"):
            return False
        snapshot = Snapshot(self.host, SANDBOX, self.progress)
        try:
            baseline = snapshot.load()
        except InvalidSnapshot:
            return False
        host = self.host
        for unit in baseline["services"]:
            host.systemctl("stop", unit)
        # No host switch until every MCU has a independently identified,
        # supported return state. Box is checked but is NEVER flashed.
        self._rollback_mcus(baseline["mcus"])
        paths, units = self._recovery_scope()
        for unit, state in baseline["services"].items():
            host.systemctl("unmask", unit)
            if state["enabled"] in ("enabled", "disabled", "masked", "not-found"):
                host.systemctl("enable" if state["enabled"] == "enabled" else "disable", unit)
                if state["enabled"] == "masked":
                    host.systemctl("mask", unit)
            else:
                raise DiagnosticHalt("unsupported baseline service state: " + str(state))
        snapshot.restore(baseline, paths, units)
        host.systemctl("daemon-reload")
        snapshot.verify(baseline)
        for unit, state in baseline["services"].items():
            actual = host.service_enabled(unit)
            if actual != state["enabled"] and not (state["enabled"] == "not-found" and actual == "disabled"):
                raise DiagnosticHalt("service restore mismatch: " + unit)
        self._verify_mcu_baseline(baseline["mcus"])
        for unit, state in baseline["services"].items():
            if state["active"] == "active":
                host.systemctl("start", unit)
            elif state["active"] != "inactive":
                raise DiagnosticHalt("unsupported baseline active state: " + unit)
        for unit, state in baseline["services"].items():
            if host.service_active(unit) != state["active"]:
                raise DiagnosticHalt("service active mismatch: " + unit)
        self.progress.done("restored", "verified host and MCU baseline; recovery retained")
        self.report.append("modern state restored from persistent baseline")
        return True

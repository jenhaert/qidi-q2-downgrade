"""Engine tests: full run, idempotency, interruptions, restore semantics."""

import hashlib
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path

from q2m import migrate, migrate_data
from q2m.host import LocalHost
from q2m.progress import Progress

REPO = Path(__file__).resolve().parent.parent

STUB_SYSTEMCTL = r'''#!/usr/bin/env python3
import json, os, sys
state_path = os.environ["Q2M_SYSTEMCTL_STATE"]
state = {"units": {}}
if os.path.exists(state_path):
    state = json.load(open(state_path))
args = sys.argv[1:]
verb = args[0] if args else ""
name = args[1] if len(args) > 1 else ""
if name and not (name.endswith(".service") or name.endswith(".path")):
    name = name + ".service"
units = state.setdefault("units", {})
def save():
    json.dump(state, open(state_path, "w"))
if verb == "daemon-reload":
    save(); sys.exit(0)
if verb in ("stop", "start", "restart"):
    if name:
        prev = units.get(name, {})
        units[name] = {"active": "inactive" if verb == "stop" else "active",
                       "enabled": prev.get("enabled", "disabled")}
    save(); sys.exit(0)
if verb in ("enable", "disable", "mask", "unmask"):
    prev = units.get(name, {})
    enabled = {"enable": "enabled", "disable": "disabled",
               "mask": "masked", "unmask": "disabled"}[verb]
    units[name] = {"active": prev.get("active", "inactive"), "enabled": enabled}
    save(); sys.exit(0)
if verb == "is-enabled":
    unit = units.get(name)
    print(unit["enabled"] if unit else "not-found")
    sys.exit(0 if unit else 1)
if verb == "is-active":
    unit = units.get(name)
    print(unit["active"] if unit else "inactive")
    sys.exit(0)
sys.exit(1)
'''

MODERN_UNITS = {
    "qidi-client.service": (
        "[Unit]\nDescription=QIDIClient\n\n[Service]\n"
        "ExecStart=bash /home/qidi/QIDI_Client/bin/start.sh\n\n"
        "[Install]\nWantedBy=multi-user.target\n"),
    "qidi-tuning.service": (
        "[Unit]\nDescription=tuning\n\n[Service]\n"
        "ExecStart=/bin/true\n\n[Install]\nWantedBy=multi-user.target\n"),
    "algo_app.service": (
        "[Unit]\nDescription=algo\n\n[Service]\n"
        "ExecStart=/usr/local/bin/algo_app/main\n\n"
        "[Install]\nWantedBy=multi-user.target\n"),
    "klipper.service": (
        "[Unit]\nDescription=K\n\n[Service]\nUser=qidi\n"
        "ExecStart=/home/qidi/klippy-env/bin/python klippy.py\n\n"
        "[Install]\nWantedBy=multi-user.target\n"),
    "moonraker.service": (
        "[Unit]\nDescription=M\n\n[Service]\nUser=qidi\n"
        "ExecStart=/home/qidi/moonraker-env/bin/python moonraker.py\n\n"
        "[Install]\nWantedBy=multi-user.target\n"),
}
MODERN_SAVED = ("[Variables]\nlast_load_slot = 'slot16'\n"
                "modern_only_var = 1\n")
MODERN_PASSWD = ("root:x:0:0:root:/root:/bin/bash\n"
                 "linaro:x:1000:1000:linaro,,,:/home/linaro:/bin/bash\n"
                 "mks:x:1001:111::/home/mks:/bin/bash\n")
MODERN_GROUP = ("tty:x:5:mks\ndialout:x:20:linaro,mks\n"
                "video:x:44:linaro,mks\nnetdev:x:111:linaro,mks\n"
                 "moonraker-admin:x:112:\n")
MODERN_SUDOERS = ("Defaults env_reset\nroot ALL=(ALL:ALL) ALL\n"
                  "%sudo ALL=(ALL) NOPASSWD: ALL\n")


class EngineTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.root = self.tmp / "root"
        self.refs = self.tmp / "refs"
        self._build_modern_fixture()
        self._build_references()
        self.state_path = self.tmp / "systemctl-state.json"
        initial = {"units": {
            "qidi-client.service": {"active": "active", "enabled": "enabled"},
            "qidi-tuning.service": {"active": "active", "enabled": "enabled"},
            "algo_app.service": {"active": "active", "enabled": "enabled"},
            "klipper.service": {"active": "active", "enabled": "enabled"},
            "moonraker.service": {"active": "active", "enabled": "enabled"},
        }}
        self.state_path.write_text(json.dumps(initial))
        os.environ["Q2M_SYSTEMCTL_STATE"] = str(self.state_path)
        stub = self.tmp / "systemctl-stub.py"
        stub.write_text(STUB_SYSTEMCTL)
        self.host = LocalHost(root=str(self.root),
                              systemctl_cmd=(sys.executable, str(stub)))
        self.progress = Progress(self.tmp / "progress.json")
        self.flasher = migrate.SimulatedFlasher()
        self.engine = migrate.MigrationEngine(
            self.host, self.flasher, self.progress, self._refs_dict())

    def _refs_dict(self):
        return {
            "legacy_tree": str(self.refs / "legacy-tree"),
            "factory_complement": str(self.refs / "factory-complement"),
            "units_dir": str(REPO / "references/units"),
            "env_dir": str(REPO / "references/env"),
            "legacy_config_dir": str(REPO / "references/legacy-config"),
            "sudoers": str(REPO / "references/sudoers"),
            "database": str(self.refs / "legacy-db"),
            "firmware_mainboard": (str(self.refs / "QD_Q2_MCU"),
                                   self._fw_hash("QD_Q2_MCU")),
            "firmware_toolhead": (str(self.refs / "QD_Q2_THR"),
                                  self._fw_hash("QD_Q2_THR")),
        }

    def _fw_hash(self, name):
        return hashlib.sha256((self.refs / name).read_bytes()).hexdigest()

    def _build_modern_fixture(self):
        qidi = self.root / "home/qidi"
        (qidi / "QIDI_Client/bin").mkdir(parents=True)
        (qidi / "QIDI_Client/bin/qidiclient").write_bytes(b"MODERN-CLIENT")
        (qidi / "printer_data/config").mkdir(parents=True)
        (qidi / "printer_data/gcodes").mkdir(parents=True)
        (qidi / "printer_data/database").mkdir(parents=True)
        (qidi / "update").mkdir(parents=True)
        (qidi / "klipper").mkdir()
        (qidi / "moonraker").mkdir()
        (qidi / "iso_version.txt").write_text(
            "[2026-08-05 20:38:01] Add QD_Q2_01.01.02.04\n")
        (qidi / "QIDI_Client/bin/start.sh").write_text("# modern\n")
        (qidi / "printer_data/config/printer.cfg").write_text("# modern layout\n")
        (qidi / "printer_data/config/saved_variables.cfg").write_text(MODERN_SAVED)
        (qidi / "printer_data/config/MCU_ID.cfg").write_text(
            "[mcu]\nserial: /dev/serial/by-id/usb-Klipper_QIDI_MAIN_V2_1.0.9_X-if00\n"
            "restart_method: command\n")
        (qidi / "printer_data/gcodes/job.gcode").write_text("; a print\n")
        (qidi / "printer_data/database/moonraker-sql.db").write_bytes(b"MODERN-DB")
        (qidi / "update/firmware_manifest.json").write_text('{"SOC": {}}')
        (qidi / "mcu_box_to_v2_1.1.3.bin").write_bytes(b"BOX-FW")
        units = self.root / "etc/systemd/system"
        units.mkdir(parents=True)
        for name, content in MODERN_UNITS.items():
            (units / name).write_text(content)
        etc = self.root / "etc"
        (etc / "passwd").write_text(MODERN_PASSWD)
        (etc / "group").write_text(MODERN_GROUP)
        (etc / "sudoers").write_text(MODERN_SUDOERS)
        os.symlink(str(self.root / "home/qidi"), str(self.root / "home/mks"))

    def _build_references(self):
        # The 1.1.1 deb tree: klipper source, QD_Q2, printer_data skeleton
        # — but NO venv binaries, no crowsnest, no moonraker-env (the deb
        # does not ship them).
        tree = self.refs / "legacy-tree"
        for rel in ("klipper/klippy", "moonraker/moonraker",
                    "fluidd", "QD_Q2/bin",
                    "printer_data/config", "printer_data/systemd",
                    "printer_data/comms", "printer_data/logs"):
            (tree / rel).mkdir(parents=True, exist_ok=True)
        (tree / "klipper/klippy/klippy.py").write_text("# klippy\n")
        (tree / "moonraker/moonraker/moonraker.py").write_text("# moonraker\n")
        (tree / "QD_Q2/bin/client").write_bytes(b"LEGACY-CLIENT")
        (tree / "QD_Q2/bin/start.sh").write_text("#!/bin/bash\nclient\n")
        for script in ("mcu_update.sh", "mcu_update_THR.sh", "mcu_update_BOX.sh"):
            (tree / script).write_text("#!/bin/bash\n")
        (tree / "iso_version.txt").write_text("KLP_IMG_QD_Q2_V1.0.0_20250319_Release\n")
        for item in (REPO / "references/legacy-config").iterdir():
            if item.is_file():
                (tree / "printer_data/config" / item.name).write_bytes(item.read_bytes())
        # The factory complement (recovery-image components the deb lacks):
        # venv binaries, crowsnest, klipper_mcu, the QIDILink client.
        comp = self.refs / "factory-complement"
        (comp / "home/mks/klippy-env/bin").mkdir(parents=True)
        (comp / "home/mks/moonraker-env/bin").mkdir(parents=True)
        (comp / "home/mks/crowsnest").mkdir(parents=True)
        (comp / "usr/local/bin").mkdir(parents=True)
        (comp / "root/QIDILink-client").mkdir(parents=True)
        (comp / "home/mks/klippy-env/bin/python").write_text("#!/bin/sh\n")
        (comp / "home/mks/moonraker-env/bin/python").write_text("#!/bin/sh\n")
        (comp / "home/mks/crowsnest/crowsnest").write_text("#!/bin/sh\n")
        (comp / "usr/local/bin/crowsnest").symlink_to("/home/mks/crowsnest/crowsnest")
        (comp / "usr/local/bin/klipper_mcu").write_bytes(b"KLIPPER-MCU-STUB")
        (comp / "root/QIDILink-client/frpc").write_bytes(b"FRPC-STUB")
        (self.refs / "legacy-db").write_bytes(b"LEGACY-DB")
        (self.refs / "QD_Q2_MCU").write_bytes(b"FW-MAIN-1.0.4")
        (self.refs / "QD_Q2_THR").write_bytes(b"FW-THR-1.0.5")


class FullRunTests(EngineTestBase):
    def test_full_run_completes_and_validates(self):
        result = self.engine.run()
        self.assertEqual(result["status"], "complete", result["report"])
        # structure
        self.assertFalse(self.host.is_symlink("/home/mks"))
        self.assertTrue(self.host.is_dir("/home/mks"))
        self.assertFalse(self.host.exists("/home/qidi"))
        # services
        for unit in migrate.LEGACY_UNITS:
            self.assertTrue(self.host.exists(f"/etc/systemd/system/{unit}.service"))
            self.assertEqual(self.host.service_enabled(f"{unit}.service"), "enabled")
        for unit in migrate.MODERN_DISABLED_MASKED:
            self.assertEqual(self.host.service_enabled(f"{unit}.service"), "masked")
        # environment files exist and units resolve
        for env in ("klipper.env", "moonraker.env"):
            self.assertTrue(self.host.exists(
                "/home/mks/printer_data/systemd/" + env))
        # privileges
        self.assertIn("mks ALL=(ALL:ALL) ALL", self.host.read_text("/etc/sudoers"))
        # package switch
        self.assertEqual(self.host.package_version("qidi-q2-system"), "1.1.1")
        self.assertIsNone(self.host.package_version("qd-q2-system"))
        # data conversion: legacy defaults byte-identical, gcodes preserved
        saved = self.host.read_file("/home/mks/printer_data/config/saved_variables.cfg")
        reference = (REPO / "references/legacy-config/saved_variables.cfg.bak").read_bytes()
        self.assertEqual(saved, reference)
        self.assertEqual(migrate_data.count_variables(saved.decode()), 117)
        self.assertEqual(migrate_data.last_load_slot(saved.decode()), "slot-1")
        self.assertTrue(self.host.exists("/home/mks/printer_data/gcodes/job.gcode"))
        self.assertEqual(self.host.read_file(
            "/home/mks/printer_data/database/legacy-db"), b"LEGACY-DB")
        # MCU: mainboard/toolhead flashed, box untouched, no bootloader write
        self.assertEqual(self.flasher.version("mainboard"), "1.0.4")
        self.assertEqual(self.flasher.version("toolhead"), "1.0.5")
        self.assertEqual([r for r, _ in self.flasher.flash_log],
                         ["mainboard", "toolhead"])
        self.assertEqual(self.flasher.bootloader_writes, 0)
        # MCU_ID from post-flash detection
        mcu_id = self.host.read_text("/home/mks/printer_data/config/MCU_ID.cfg")
        self.assertIn("QIDI_MAIN_V2_1.0.4_570932373534350F35353635", mcu_id)
        self.assertIn("restart_method: command", mcu_id)
        # sandbox survives the automatic run — it is only consumed by the
        # separate finalize() step after the user's device acceptance
        self.assertTrue(self.host.exists("/root/q2_migration_backup"))
        for step in migrate.STEP_ORDER:
            self.assertTrue(self.progress.is_done(step))
        self.assertFalse(self.progress.is_done("finalized"))

    def test_finalize_consumes_sandbox_after_acceptance(self):
        self.engine.run()
        from acceptance_fixtures import approve_lab
        approve_lab(self, self.engine)
        self.assertTrue(self.host.exists("/root/q2_migration_backup"))
        result = self.engine.finalize()
        self.assertEqual(result["status"], "finalized")
        self.assertFalse(self.host.exists("/root/q2_migration_backup"))
        self.assertTrue(self.progress.is_done("finalized"))
        # the cheap restore point is gone: only RKFW remains
        self.assertFalse(self.engine.restore_modern())
        again = self.engine.finalize()
        self.assertEqual(again["status"], "already-finalized")

    def test_finalize_requires_complete_migration(self):
        self.engine.run(until="structure_swap")
        with self.assertRaises(RuntimeError):
            self.engine.finalize()

    def test_restore_modern_rolls_back_flashed_mcus(self):
        self.engine.run()
        self.assertEqual(self.flasher.version("mainboard"), "1.0.4")
        self.assertEqual(self.flasher.version("toolhead"), "1.0.5")
        self.assertTrue(self.engine.restore_modern())
        # Issue #27 guard: the restored modern system must not keep legacy
        # MCU firmware — both go back to their modern versions
        self.assertEqual(self.flasher.version("mainboard"), "02.01.01.09")
        self.assertEqual(self.flasher.version("toolhead"), "02.02.01.08")
        self.assertIn("MCU rollback: mainboard->02.01.01.09, "
                      "toolhead->02.02.01.08", self.engine.report)
        self.assertTrue(self.host.is_symlink("/home/mks"))

    def test_second_run_is_idempotent(self):
        self.engine.run()
        flashes_before = len(self.flasher.flash_log)
        result = self.engine.run()
        self.assertEqual(result["status"], "complete")
        self.assertTrue(all(line.startswith("skip")
                            for line in result["report"][:len(migrate.STEP_ORDER)]))
        self.assertEqual(len(self.flasher.flash_log), flashes_before)
        self.assertTrue(self.host.is_dir("/home/mks"))
        self.assertFalse(self.host.exists("/home/qidi"))

    def test_connection_lost_resumes_after_reconnect(self):
        # transport break mid-run: the step stays not-done, a fresh run
        # with the same progress store resumes idempotently
        import unittest.mock as mock
        from q2m.host import HostConnectionError
        original_write_file = self.host.write_file
        calls = {"n": 0}

        def flaky_write(path, data):
            calls["n"] += 1
            if calls["n"] == 3:  # break inside services_legacy
                raise HostConnectionError("SSH connection lost (exit 255)")
            return original_write_file(path, data)

        self.engine.host.write_file = flaky_write
        result = self.engine.run()
        self.assertEqual(result["status"], "connection-lost")
        self.assertTrue(any("lost" in r for r in [result["reason"]]))
        self.assertFalse(self.progress.is_done("services_legacy"))
        # reconnected: a fresh engine instance finishes the run
        del self.engine.host.write_file
        self.engine.host.write_file = original_write_file
        engine = migrate.MigrationEngine(self.host, self.flasher,
                                          self.progress, self._refs_dict())
        resumed = engine.run()
        self.assertEqual(resumed["status"], "complete", resumed["report"])
        self.assertTrue(self.host.is_dir("/home/mks"))
        self.assertEqual(self.host.package_version("qidi-q2-system"), "1.1.1")


class InterruptionTests(EngineTestBase):
    def test_interrupt_before_structure_swap_is_restorable(self):
        result = self.engine.run(until="structure_swap")
        self.assertEqual(result["status"], "interrupted")
        self.assertEqual(result["interrupted_before"], "structure_swap")
        # sandbox holds the modern tree; /home/mks still the (dangling) symlink
        self.assertTrue(self.host.exists("/root/q2_migration_backup/qidi"))
        restored = self.engine.restore_modern()
        self.assertTrue(restored)
        self.assertTrue(self.host.is_symlink("/home/mks"))
        self.assertEqual(self.host.readlink("/home/mks"), "/home/qidi")
        self.assertTrue(self.host.is_dir("/home/qidi"))
        self.assertEqual(self.host.service_enabled("qidi-client.service"), "enabled")
        # No registry existed before migration; restore must not invent one.
        self.assertIsNone(self.host.package_version("qd-q2-system"))
        self.assertTrue(self.progress.is_done("preflight"))
        self.assertTrue(self.progress.is_done("restored"))

    def test_interrupt_at_package_switch_then_resume_completes(self):
        result = self.engine.run(until="package_switch")
        self.assertEqual(result["status"], "interrupted")
        self.assertTrue(self.host.is_dir("/home/mks"))
        self.assertFalse(self.host.exists("/home/qidi"))
        # resume through a fresh engine instance (same progress store)
        engine = migrate.MigrationEngine(self.host, self.flasher,
                                         self.progress, self._refs_dict())
        resumed = engine.run()
        self.assertEqual(resumed["status"], "complete", resumed["report"])
        self.assertTrue(self.host.is_dir("/home/mks"))
        self.assertEqual(self.host.package_version("qidi-q2-system"), "1.1.1")

    def test_unclear_flash_halts_and_resume_verifies_actual_state(self):
        self.flasher.flash_result = "unclear"
        result = self.engine.run()
        self.assertEqual(result["status"], "diagnostic-halt")
        self.assertIn("unclear", result["reason"])
        # the write silently applied — the realistic unclear case
        self.assertEqual(self.flasher.version("mainboard"), "1.0.4")
        self.assertFalse(self.progress.is_done("mcu_flash"))
        # diagnosis resolved: next flashes report ok; resume must NOT re-flash
        self.flasher.flash_result = "ok"
        engine = migrate.MigrationEngine(self.host, self.flasher,
                                          self.progress, self._refs_dict())
        resumed = engine.run()
        self.assertEqual(resumed["status"], "complete", resumed["report"])
        roles = [role for role, _ in self.flasher.flash_log]
        self.assertEqual(roles, ["mainboard", "toolhead"])
        self.assertIn("already at target 1.0.4", " ".join(resumed["report"]))
        self.assertTrue(self.host.exists("/home/mks/printer_data/config/MCU_ID.cfg"))

    def test_restore_unavailable_after_cleanup(self):
        # since cleanup moved to the separate finalize() step, restore
        # stays available after the run and is only blocked by finalize
        self.engine.run()
        self.assertTrue(self.engine.restore_modern())


if __name__ == "__main__":
    unittest.main()

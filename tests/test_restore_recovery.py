"""Persistent lab recovery contracts; never contacts hardware."""
import json
import os
import stat
from pathlib import Path
from test_migrate_engine import EngineTestBase
from q2m import migrate
from q2m.progress import Progress

class HostRecoveryTests(EngineTestBase):
    def fresh(self):
        return migrate.MigrationEngine(self.host, self.flasher,
                                      Progress(self.tmp / "progress.json"), self._refs_dict())

    def test_roundtrip_persistent_snapshot_and_journal(self):
        sentinels = ["/etc/systemd/system/klipper.service", "/etc/sudoers",
                     "/usr/local/bin/klipper_mcu", "/root/QIDILink-client/frpc"]
        for p in sentinels:
            self.host.write_file(p, ("BASELINE:" + p).encode())
            os.chmod(self.host.abs(p), 0o640)
        # Preserve a link AND the overwritten target's bytes/metadata.
        self.host.write_file("/etc/real-sudoers", b"original-target")
        self.host.remove("/etc/sudoers")
        os.symlink("real-sudoers", self.host.abs("/etc/sudoers"))
        baseline = {p: (Path(self.host.abs(p)).read_bytes(), os.lstat(self.host.abs(p))) for p in sentinels}
        self.host.write_file("/usr/local/bin/unrelated", b"KEEP")
        self.assertEqual(self.engine.run()["status"], "complete")
        self.host.write_file("/usr/local/bin/new-unrelated", b"KEEP-NEW")
        for _ in range(2):
            engine = self.fresh()
            self.assertTrue(engine.restore_modern())
            for p, (data, meta) in baseline.items():
                self.assertEqual(Path(self.host.abs(p)).read_bytes(), data, p)
                now = os.lstat(self.host.abs(p))
                self.assertEqual((stat.S_IMODE(now.st_mode), now.st_uid, now.st_gid),
                                 (stat.S_IMODE(meta.st_mode), meta.st_uid, meta.st_gid), p)
            self.assertTrue(self.host.is_symlink("/etc/sudoers"))
            self.assertEqual(self.host.read_file("/etc/real-sudoers"), b"original-target")
            self.assertFalse(self.host.exists("/etc/systemd/system/makerbase-client.service"))
            self.assertFalse(self.host.exists("/usr/local/bin/crowsnest"))
            self.assertEqual(self.host.read_file("/usr/local/bin/new-unrelated"), b"KEEP-NEW")
            self.assertTrue(self.host.exists(migrate.SANDBOX + "/qidi"))
            journal = Progress(self.tmp / "progress.json")
            self.assertTrue(journal.is_done("preflight"))
            self.assertTrue(journal.is_done("restored"))
            self.assertEqual(self.host.service_active("klipper"), "active")
            self.assertEqual(self.host.service_enabled("qidi-tuning"), "enabled")
            self.assertFalse(self.host.exists("/var/lib/q2m/package-state.json"))

    def test_failed_flash_does_not_restore_host_or_consume_recovery(self):
        self.engine.run()
        original = self.flasher.flash
        self.flasher.flash = lambda *a, **k: {"status": "failed"}
        with self.assertRaises(migrate.DiagnosticHalt):
            self.engine.restore_modern()
        self.assertTrue(self.host.is_dir("/home/mks"))
        self.assertFalse(self.host.exists("/home/qidi"))
        self.assertTrue(self.host.exists(migrate.SANDBOX + "/qidi"))
        self.assertTrue(Progress(self.tmp / "progress.json").is_done("validate"))
        self.assertFalse(Progress(self.tmp / "progress.json").is_done("restored"))
        self.assertEqual(self.host.service_active("klipper"), "inactive")
        self.flasher.flash = original
        self.assertTrue(self.fresh().restore_modern())

    def test_ok_wrong_version_and_unknown_states_fail_closed(self):
        self.engine.run()
        self.flasher.flash = lambda *a, **k: {"status": "ok"}
        with self.assertRaises(migrate.DiagnosticHalt):
            self.engine.restore_modern()
        self.flasher.state["mainboard"]["version"] = "alien-1.0.9"
        with self.assertRaises(migrate.DiagnosticHalt):
            self.fresh().restore_modern()
        self.assertFalse(self.progress.is_done("restored"))
        self.assertTrue(self.host.exists(migrate.SANDBOX + "/qidi"))

    def test_response_lost_after_flash_is_identified_and_never_reflashed(self):
        self.engine.run()
        original = self.flasher.flash
        def lose_ack(role, digest, target_version=None):
            original(role, digest, target_version)
            raise TimeoutError("write durable; response lost")
        self.flasher.flash = lose_ack
        # First attempt may halt after independent Identify; a fresh retry
        # must neither reflash already-restored MCUs nor consume the baseline.
        try:
            self.engine.restore_modern()
        except migrate.DiagnosticHalt:
            pass
        self.flasher.flash = original
        self.assertTrue(self.fresh().restore_modern())
        roles = [role for role, _ in self.flasher.flash_log]
        self.assertEqual(roles.count("mainboard"), 2)
        self.assertEqual(roles.count("toolhead"), 2)

    def test_zero_one_two_legacy_and_documented_version_alias(self):
        for count in range(3):
            with self.subTest(count=count):
                self.setUp()
                self.flasher.state["mainboard"]["version"] = "02.01.01.09"
                self.assertEqual(self.engine.run(until="mcu_flash")["status"], "interrupted")
                for role in ("mainboard", "toolhead")[:count]:
                    self.flasher.state[role]["version"] = migrate.MCU_TARGETS[role]
                self.assertTrue(self.engine.restore_modern())
                self.assertEqual(len(self.flasher.flash_log), count)
                self.assertNotIn("box", [role for role, _ in self.flasher.flash_log])

    def test_box_drift_and_unreachable_identify_halt(self):
        self.engine.run()
        self.flasher.state["box"]["version"] = "unknown"
        with self.assertRaises(migrate.DiagnosticHalt):
            self.engine.restore_modern()
        self.assertFalse(self.host.exists("/home/qidi"))
        self.flasher.state["box"]["version"] = "1.1.3"
        original = self.flasher.flash
        def lose_identify(role, digest, target_version=None):
            original(role, digest, target_version)
            self.flasher.version = lambda role: (_ for _ in ()).throw(TimeoutError("identify lost"))
            raise TimeoutError("ACK lost")
        self.flasher.flash = lose_identify
        with self.assertRaises(migrate.DiagnosticHalt):
            self.engine.restore_modern()
        self.assertFalse(self.host.exists("/home/qidi"))
        self.assertTrue(self.host.exists(migrate.SANDBOX + "/qidi"))

    def test_host_write_ack_loss_is_repeatable_from_new_reader(self):
        from q2m.host import HostConnectionError
        for failed_path in ("/home/qidi/iso_version.txt", "/etc/sudoers"):
            with self.subTest(path=failed_path):
                self.setUp()
                self.engine.run()
                original = self.host.write_file
                def lose_ack(path, data):
                    original(path, data)
                    if path == failed_path:
                        raise HostConnectionError("restore write durable; ACK lost")
                self.host.write_file = lose_ack
                with self.assertRaises(HostConnectionError):
                    self.engine.restore_modern()
                self.assertTrue(self.host.exists(migrate.SANDBOX + "/qidi"))
                self.assertFalse(Progress(self.tmp / "progress.json").is_done("restored"))
                self.host.write_file = original
                self.assertTrue(self.fresh().restore_modern())
                self.assertEqual(len(self.flasher.flash_log), 4)

    def test_byte_adapter_requires_valid_pinned_image_not_hash_only(self):
        from unittest.mock import patch
        import hashlib
        self.engine.run()
        sim = self.flasher
        class ByteAdapter:
            def __init__(self):
                self.calls = []
            def version(self, role):
                return sim.version(role)
            def flash(self, *args, **kwargs):
                raise AssertionError("hash-only interface must not be used")
            def flash_image(self, role, image, expected_sha256, target_version):
                self.calls.append((role, image, expected_sha256))
                sim.state[role]["version"] = target_version
                return {"status": "ok"}
        adapter = ByteAdapter()
        self.engine.flasher = adapter
        # First no file, then corrupt bytes: both must stop before flash.
        self.engine.refs["modern_firmware_dir"] = str(self.refs)
        for role, (_, filename, _) in migrate.MODERN_MCU_TARGETS.items():
            (self.refs / filename).write_bytes(b"corrupt")
        with self.assertRaises(migrate.DiagnosticHalt):
            self.engine.restore_modern()
        self.assertEqual(adapter.calls, [])
        # Test-only pinned manifest tests byte binding, not firmware provenance.
        targets = {role: (version, filename, hashlib.sha256((role + "-fixture").encode()).hexdigest())
                   for role, (version, filename, _) in migrate.MODERN_MCU_TARGETS.items()}
        for role, (_, filename, _) in targets.items():
            (self.refs / filename).write_bytes((role + "-fixture").encode())
        with patch.dict(migrate.MODERN_MCU_TARGETS, targets):
            self.assertTrue(self.engine.restore_modern())
        self.assertEqual([image for _, image, _ in adapter.calls], [b"mainboard-fixture", b"toolhead-fixture"])

    def test_mask_links_registry_and_environment_roundtrip(self):
        self.host.remove("/etc/systemd/system/qidi-tuning.service")
        os.symlink("/dev/null", self.host.abs("/etc/systemd/system/qidi-tuning.service"))
        links = Path(self.host.abs("/etc/systemd/system/multi-user.target.wants"))
        links.mkdir()
        (links / "klipper.service").symlink_to("../klipper.service")
        self.host.write_file("/home/qidi/printer_data/systemd/custom.env", b"ENV=original")
        self.host.install_package("qd-q2-system", "EXACT-BASELINE")
        self.host.install_package("unrelated", "7")
        registry = self.host.read_file("/var/lib/q2m/package-state.json")
        self.host.systemctl("mask", "qidi-tuning")
        self.host.systemctl("stop", "qidi-tuning")
        result = self.engine.run()
        self.assertEqual(result["status"], "complete", result)
        (links / "makerbase-client.service").symlink_to("../makerbase-client.service")
        self.assertTrue(self.engine.restore_modern())
        self.assertEqual(self.host.read_file("/var/lib/q2m/package-state.json"), registry)
        self.assertEqual(self.host.service_enabled("qidi-tuning"), "masked")
        self.assertEqual(self.host.service_active("qidi-tuning"), "inactive")
        self.assertEqual(os.readlink(links / "klipper.service"), "../klipper.service")
        self.assertFalse(os.path.lexists(links / "makerbase-client.service"))
        self.assertEqual(self.host.read_file("/home/qidi/printer_data/systemd/custom.env"), b"ENV=original")

    def test_corrupt_snapshot_halts_before_restore_mutations(self):
        self.engine.run()
        self.host.write_file(migrate.SANDBOX + "/baseline.json", b"{}")
        calls = list(self.host.service_calls)
        self.assertFalse(self.engine.restore_modern())
        self.assertEqual(self.host.service_calls, calls)
        self.assertTrue(self.host.exists(migrate.SANDBOX + "/qidi"))

    def test_restored_history_cannot_resume_or_finalize_old_migration(self):
        self.engine.run()
        self.engine.restore_modern()
        engine = self.fresh()
        self.assertEqual(engine.run()["status"], "diagnostic-halt")
        with self.assertRaises(RuntimeError):
            engine.finalize()
        self.assertTrue(self.host.exists(migrate.SANDBOX + "/qidi"))

    def test_empty_sandbox_is_not_a_backup(self):
        self.host.mkdir(migrate.SANDBOX)
        before = list(self.host.service_calls)
        result = self.engine.run()
        self.assertEqual(result["status"], "diagnostic-halt")
        self.assertEqual(self.host.service_calls, before)
        self.assertTrue(self.host.is_dir("/home/qidi"))
        self.assertFalse(self.engine.restore_modern())

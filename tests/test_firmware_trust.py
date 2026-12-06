"""Phase6a: recorded archive trust, real CLI preflight, immutable flash bytes.

The local original archive is read only after its independently recorded pin
matches. No printer/SSH/download/installer is used; test manifest patches in
other CLI fixtures qualify dummy bytes only, not provenance.
"""
import argparse
import contextlib
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from unittest import mock
import zipfile

from q2m import cli, firmware, migrate
from test_migrate_engine import EngineTestBase

ARCHIVE_SHA256 = "4c7d0f5b52d1a780f3e02b92bea6c7b751690c2b4da529eafd2ceb662241ecb7"

class FirmwareTrustTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        archive = Path(__file__).resolve().parents[2] / "firmware/Q2_V1.1.1.zip"
        raw = archive.read_bytes()
        assert len(raw) == 137130401
        assert hashlib.sha256(raw).hexdigest() == ARCHIVE_SHA256
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            cls.images = {"mainboard": z.read("QD_Q2_MCU"), "toolhead": z.read("QD_Q2_THR")}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.legacy = self.root / "legacy"; self.legacy.mkdir()
        self.database = self.root / "database"; self.database.write_bytes(b"LAB database")
        self.paths = {}
        for role, image in self.images.items():
            p = self.root / role; p.write_bytes(image); self.paths[role] = p
        self.args = argparse.Namespace(legacy_tree=str(self.legacy), database=str(self.database),
            mcu_fw=str(self.paths["mainboard"]), thr_fw=str(self.paths["toolhead"]))

    def refs(self):
        return cli._build_refs(self.args, self.root / "refs", self.root / "firmware")

    def test_existing_tampered_files_are_not_their_own_trust_anchor(self):
        for role in self.paths:
            with self.subTest(role=role), contextlib.redirect_stdout(io.StringIO()) as out:
                self.paths[role].write_bytes(b"X" * len(self.images[role]))
                self.assertIsNone(self.refs(), "selected file authenticated itself")
                self.assertIn("Firmware", out.getvalue())
                self.paths[role].write_bytes(self.images[role])

    def test_component_pins_are_derived_from_recorded_original_archive(self):
        manifest = getattr(firmware, "LEGACY_COMPONENTS", None)
        self.assertIsNotNone(manifest, "missing independent component manifest")
        refs = self.refs()
        for role, member in (("mainboard", "QD_Q2_MCU"), ("toolhead", "QD_Q2_THR")):
            with self.subTest(role=role):
                entry = manifest[role]
                self.assertEqual(entry["archive"], "Q2_V1.1.1.zip")
                self.assertEqual(entry["archive_sha256"], ARCHIVE_SHA256)
                self.assertEqual(entry["member"], member)
                self.assertEqual(entry["size"], len(self.images[role]))
                self.assertEqual(entry["sha256"], hashlib.sha256(self.images[role]).hexdigest())
                self.assertEqual(refs["firmware_" + role], (str(self.paths[role]), entry["sha256"]))

    def test_missing_and_truncated_files_fail_independently_of_manifest(self):
        for role in self.paths:
            with self.subTest(role=role), contextlib.redirect_stdout(io.StringIO()):
                self.paths[role].unlink()
                self.assertIsNone(self.refs())
                self.paths[role].write_bytes(self.images[role][:-1])
                self.assertIsNone(self.refs())
                self.paths[role].write_bytes(self.images[role])

    def test_component_manifest_is_immutable_at_both_levels(self):
        with self.assertRaises(TypeError):
            firmware.LEGACY_COMPONENTS["mainboard"] = {}  # type: ignore[index]
        with self.assertRaises(TypeError):
            firmware.LEGACY_COMPONENTS["mainboard"]["sha256"] = "0" * 64  # type: ignore[index]

    def test_unreadable_input_is_a_firmware_diagnostic(self):
        for error in (PermissionError("LAB permission denied"), IsADirectoryError("LAB directory")):
            with self.subTest(error=type(error).__name__), \
                    mock.patch.object(Path, "read_bytes", side_effect=error), \
                    contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertIsNone(self.refs())
                self.assertIn("Firmware", out.getvalue())

    def test_tamper_fails_before_host_and_journal_even_in_approved_lab(self):
        self.paths["mainboard"].write_bytes(b"ALREADY TAMPERED")
        common = ["--lab-root", str(self.root / "not-created"),
            "--legacy-tree", str(self.legacy), "--database", str(self.database),
            "--mcu-fw", str(self.paths["mainboard"]), "--thr-fw", str(self.paths["toolhead"])]
        for mode in ("run", "finalize"):
            for approved in (False, True):
                with self.subTest(mode=mode, approved=approved), \
                    mock.patch("q2m.host.LocalHost", side_effect=AssertionError("host setup reached")) as host, \
                    mock.patch("q2m.progress.Progress", side_effect=AssertionError("journal setup reached")) as journal, \
                    contextlib.redirect_stdout(io.StringIO()):
                    self.assertEqual(cli.main(common + (["--approve"] if approved else []) + [mode]), 2 if approved else 3)
                    host.assert_not_called(); journal.assert_not_called()
                    self.assertFalse((self.root / "not-created").exists())

class FirmwareByteBoundaryTests(EngineTestBase):
    def test_disappeared_image_at_dispatch_halts_without_flash(self):
        result = self.engine.run(until="mcu_flash")
        self.assertEqual(result["status"], "interrupted", result)
        Path(self.engine.refs["firmware_mainboard"][0]).unlink()
        with self.engine._target_session():
            with self.assertRaisesRegex(migrate.DiagnosticHalt, "firmware.*unavailable"):
                self.engine._step_mcu_flash()
        self.assertEqual(self.flasher.flash_log, [])

    def test_validation_requires_bound_application_intents_not_simulator_metadata(self):
        import copy
        result = self.engine.run()
        self.assertEqual(result["status"], "complete", result)
        original = copy.deepcopy(self.progress.data["intents"])
        key = "mcu_flash.mainboard"
        for change in ("missing", "malformed", "binding", "target", "sha256", "box"):
            with self.subTest(change=change):
                intents = copy.deepcopy(original)
                if change == "missing":
                    del intents[key]
                elif change == "malformed":
                    intents[key] = None
                elif change == "binding":
                    intents[key]["binding"]["run_id"] = "foreign"
                elif change in ("target", "sha256"):
                    intents[key]["operation"][change] = "foreign"
                else:
                    intents["mcu_flash.box"] = copy.deepcopy(intents[key])
                self.progress.data["intents"] = intents
                with self.assertRaises(migrate.DiagnosticHalt):
                    self.engine._validate_state()
        self.progress.data["intents"] = original

    def test_preflight_then_changed_path_is_rechecked_before_flash(self):
        self.engine._verify_firmware_images()
        Path(self.engine.refs["firmware_mainboard"][0]).write_bytes(b"tampered after preflight")
        with self.assertRaisesRegex(migrate.DiagnosticHalt, "hash mismatch"):
            self.engine._verify_firmware_images()
        self.assertEqual(self.flasher.flash_log, [])

    def test_forward_adapter_receives_exact_checked_bytes_not_reopened_path(self):
        model = self.flasher
        images = {role: Path(self.engine.refs["firmware_" + role][0]).read_bytes()
                  for role in ("mainboard", "toolhead")}
        calls = []
        case = self
        class Adapter:
            def version(self, role): return model.version(role)
            def serial_listing(self): return model.serial_listing()
            def flash_image(self, role, image, *, expected_sha256, target_version):
                case.assertIs(type(image), bytes)
                path = Path(case.engine.refs["firmware_" + role][0])
                path.write_bytes(b"REPLACED AT BYTE DISPATCH")
                case.assertNotEqual(path.read_bytes(), image)
                case.assertEqual(image, images[role])
                case.assertEqual(hashlib.sha256(image).hexdigest(), expected_sha256)
                calls.append(role)
                return model.flash(role, expected_sha256, target_version)
        self.engine.flasher = Adapter()
        result = self.engine.run()
        self.assertEqual(result["status"], "complete", result)
        self.assertEqual(calls, ["mainboard", "toolhead"])

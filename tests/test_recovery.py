"""Unit tests for the local-only eMMC recovery documentation."""

import hashlib
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from q2m import cli, firmware, recovery


class RecoveryTests(unittest.TestCase):
    def test_procedure_is_numbered_and_cited(self):
        steps = recovery.render_procedure()
        self.assertEqual(len(steps), 7)
        for number, step in enumerate(steps, start=1):
            self.assertTrue(step.startswith(f"{number}. "))
            self.assertIn("Quelle:", step)
        self.assertIn("QD_Update", steps[5])
        self.assertIn("FAT32", steps[5])

    def test_render_procedure_returns_a_copy(self):
        steps = recovery.render_procedure()
        steps.clear()
        self.assertEqual(len(recovery.render_procedure()), 7)

    def test_verify_missing_image(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = recovery.verify_local_image(tmp)
        self.assertEqual(
            result["name"], "KLP_IMG_QD_Q2_V1.0.1_20250505_Release(1).7z")
        self.assertFalse(result["exists"])
        self.assertEqual(result["status"], "missing")
        self.assertIn("No official publisher checksum", result["note"])

    def test_verify_present_image_hashes_without_manifest_mutation(self):
        image_name = "KLP_IMG_QD_Q2_V1.0.1_20250505_Release(1).7z"
        manifest_before = firmware.MANIFEST[image_name].copy()
        content = b"local emergency image fixture\x00"
        with tempfile.TemporaryDirectory() as tmp:
            image_path = Path(tmp) / image_name
            image_path.write_bytes(content)
            result = recovery.verify_local_image(tmp)
        self.assertTrue(result["exists"])
        self.assertEqual(result["size"], len(content))
        self.assertEqual(result["sha256"], hashlib.sha256(content).hexdigest())
        self.assertEqual(result["status"], "unverified-against-publisher")
        self.assertEqual(firmware.MANIFEST[image_name], manifest_before)

    def test_recovery_command_is_documentary_and_gated(self):
        output = io.StringIO()
        local_result = {"name": "fixture.7z", "exists": False, "status": "missing"}
        with patch("q2m.cli.recovery.verify_local_image", return_value=local_result):
            with redirect_stdout(output):
                self.assertEqual(cli.main(["recovery"]), 0)
        rendered = output.getvalue()
        self.assertIn("Notfallwiederherstellung", rendered)
        self.assertIn("QD_Update", rendered)
        self.assertIn(cli.APPROVAL_GATE, rendered)
        self.assertIn('"status": "missing"', rendered)


if __name__ == "__main__":
    unittest.main()

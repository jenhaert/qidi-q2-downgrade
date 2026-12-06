"""Local migration rights through the engine and real filesystem."""

import errno
import os
import stat
from unittest.mock import patch

from q2m.migrate import SANDBOX
from test_migrate_engine import EngineTestBase


class DataRightsTests(EngineTestBase):
    def test_converted_paths_are_owned_by_the_target_service_account(self):
        base = self.root / "home/mks/printer_data"
        result = self.engine.run(until="mcu_flash")
        self.assertEqual(result["status"], "interrupted", result)
        for rel, mode in (("config/saved_variables.cfg", 0o644),
                          ("database/legacy-db", 0o644), ("gcodes/job.gcode", 0o644),
                          ("database", 0o755), ("gcodes", 0o755),
                          ("logs", 0o755), ("comms", 0o755)):
            with self.subTest(path=rel):
                st = (base / rel).stat()
                self.assertEqual((st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)),
                                 (1001, 111, mode))
        self.assertEqual((self.root / "etc/sudoers").stat().st_uid, 0)

    def test_ownership_denial_halts_before_conversion_is_marked_done(self):
        real_chown = os.chown

        def deny_one(path, *args, **kwargs):
            if str(path).endswith("/config/saved_variables.cfg"):
                raise PermissionError(errno.EPERM, "LAB denied ownership change")
            return real_chown(path, *args, **kwargs)

        with patch("q2m.host.os.chown", side_effect=deny_one):
            result = self.engine.run(until="mcu_flash")
        self.assertEqual(result["status"], "diagnostic-halt", result)
        self.assertIn("saved_variables.cfg", result["reason"])
        self.assertFalse(self.progress.is_done("data_conversion"))
        self.assertTrue(self.host.exists(SANDBOX))
        self.assertEqual(self.flasher.flash_log, [])

    def test_resume_rejects_lost_ownership_without_flashing(self):
        self.assertEqual(self.engine.run(until="mcu_flash")["status"], "interrupted")
        path = self.root / "home/mks/printer_data/gcodes/job.gcode"
        os.chown(path, 0, 0)
        result = self.engine.run(until="mcu_detect")
        self.assertEqual(result["status"], "diagnostic-halt", result)
        self.assertIn("job.gcode", result["reason"])
        self.assertEqual(self.flasher.flash_log, [])

    def test_service_identity_is_resolved_from_target_files(self):
        passwd = self.root / "etc/passwd"
        group = self.root / "etc/group"
        passwd.write_text(passwd.read_text().replace("mks:x:1001:111:", "mks:x:3101:311:"))
        group.write_text(group.read_text().replace("netdev:x:111:", "netdev:x:311:")
                         .replace("moonraker-admin:x:112:", "moonraker-admin:x:312:"))
        result = self.engine.run(until="mcu_flash")
        self.assertEqual(result["status"], "interrupted", result)
        st = (self.root / "home/mks/printer_data/gcodes/job.gcode").stat()
        self.assertEqual((st.st_uid, st.st_gid), (3101, 311))

    def test_missing_unit_supplementary_group_halts(self):
        group = self.root / "etc/group"
        group.write_text("".join(line for line in group.read_text().splitlines(keepends=True)
                                 if not line.startswith("moonraker-admin:")))
        result = self.engine.run(until="mcu_flash")
        self.assertEqual(result["status"], "diagnostic-halt", result)
        self.assertIn("moonraker-admin", result["reason"])
        self.assertFalse(self.progress.is_done("users_privileges"))

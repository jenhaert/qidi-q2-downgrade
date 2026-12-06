"""Tests for the printer_data conversion rules (user comparison 2026-12-06)."""

import unittest
from pathlib import Path
import tempfile

from q2m import migrate_data

LEGACY_DEFAULTS = """[Variables]
last_load_slot = 'slot-1'
box_dry_material = 'PLA'
print_continue_state = 0
"""
MODERN_STATE = """[Variables]
last_load_slot = 'slot16'
some_modern_only = 1
"""
LEGACY_CONFIG = "# 1.1.1 printer.cfg fixture\n[mcu THR]\n"


def make_fixture():
    tmp = Path(tempfile.mkdtemp())
    legacy = tmp / "legacy-config"
    legacy.mkdir()
    (legacy / "printer.cfg").write_text(LEGACY_CONFIG)
    (legacy / "box.cfg").write_text("# box\n")
    for name in ("box1.cfg", "box2.cfg", "box3.cfg", "box4.cfg",
                 "gcode_macro.cfg", "drying.conf", "KAMP_Settings.cfg",
                 "moonraker.conf", "officiall_filas_list.cfg", "plr.cfg"):
        (legacy / name).write_text("# legacy\n")
    (legacy / "saved_variables.cfg.bak").write_text(LEGACY_DEFAULTS)

    modern = tmp / "printer_data"
    (modern / "gcodes").mkdir(parents=True)
    (modern / "config").mkdir()
    (modern / "config" / "saved_variables.cfg").write_text(MODERN_STATE)
    (modern / "config" / "printer.cfg").write_text("# modern layout\n")
    (modern / "gcodes" / "druck.gcode").write_text("; print\n")
    (modern / "database").mkdir()
    (modern / "database" / "moonraker-sql.db").write_bytes(b"MODERN-DB")
    return tmp, legacy, modern


class MigrateDataTests(unittest.TestCase):
    def setUp(self):
        self.tmp, self.legacy, self.modern = make_fixture()

    def test_legacy_defaults_replace_modern_variables(self):
        plan = migrate_data.convert(self.modern, self.legacy)
        variables = plan["config"]["saved_variables.cfg"].decode()
        self.assertEqual(migrate_data.count_variables(variables), 3)
        self.assertEqual(migrate_data.last_load_slot(variables), "slot-1")
        self.assertNotIn("slot16", variables)
        self.assertNotIn("some_modern_only", variables)

    def test_config_files_come_from_legacy_package(self):
        plan = migrate_data.convert(self.modern, self.legacy)
        self.assertIn("[mcu THR]", plan["config"]["printer.cfg"].decode())
        self.assertNotIn("# modern layout",
                         plan["config"]["printer.cfg"].decode())
        for name in migrate_data.LEGACY_CONFIG_FILES:
            self.assertIn(name, plan["config"])
        self.assertNotIn("MCU_ID.cfg", plan["config"])

    def test_mcu_id_is_generated_from_detection(self):
        serial = ("/dev/serial/by-id/"
                  "usb-Klipper_QIDI_MAIN_V2_1.0.4_570932373534350F35353635-if00")
        plan = migrate_data.convert(self.modern, self.legacy,
                                    detected_serial=serial)
        generated = plan["mcu_id_generated"]
        self.assertIn("[mcu]", generated)
        self.assertIn(f"serial: {serial}", generated)
        self.assertIn("restart_method: command", generated)

    def test_detect_mainboard_serial_prefers_current_naming(self):
        lines = ["usb-Klipper_qidi_qidi-box_v2_1.1.3_510048001251353035323638-if00",
                 "usb-Klipper_QIDI_MAIN_V2_1.0.4_570932373534350F35353635-if00"]
        detected = migrate_data.detect_mainboard_serial(lines)
        self.assertIsNotNone(detected)
        self.assertTrue(detected.endswith(
            "usb-Klipper_QIDI_MAIN_V2_1.0.4_570932373534350F35353635-if00"))

    def test_detect_mainboard_serial_fallback_old_name(self):
        lines = ["usb-Klipper_stm32f407xx_003500141738511936343830-if00"]
        detected = migrate_data.detect_mainboard_serial(lines)
        self.assertIsNotNone(detected)
        self.assertTrue(detected.startswith("/dev/serial/by-id/usb-Klipper_stm32f407xx_"))

    def test_gcodes_preserved_and_database_legacy(self):
        plan = migrate_data.convert(self.modern, self.legacy)
        self.assertEqual(plan["gcodes_preserved"], ["druck.gcode"])
        self.assertEqual(plan["database"], "legacy")

    def test_region_policy_is_legacy_undeclared(self):
        self.assertEqual(migrate_data.REGION_POLICY, "legacy-undeklariert")
        plan = migrate_data.convert(self.modern, self.legacy)
        self.assertEqual(plan["region"], "legacy-undeklariert")


class RealReferenceTests(unittest.TestCase):
    """Checks against the extracted references; skipped when absent."""

    LEGACY_DIR = Path("/var/home/jensh/QIDI-Q2-Research/firmware/extracted/"
                      "Q2_V1.1.1/rootfs-1.1.1/home/mks/printer_data/config")

    def test_real_legacy_defaults_have_117_keys_and_slot_minus_1(self):
        source = self.LEGACY_DIR / "saved_variables.cfg.bak"
        if not source.is_file():
            self.skipTest("1.1.1 extraction not present")
        text = source.read_text(errors="replace")
        self.assertEqual(migrate_data.count_variables(text), 117)
        self.assertEqual(migrate_data.last_load_slot(text), "slot-1")

    def test_real_legacy_config_builds(self):
        if not self.LEGACY_DIR.is_dir():
            self.skipTest("1.1.1 extraction not present")
        config = migrate_data.build_legacy_config(self.LEGACY_DIR)
        self.assertEqual(len(config), len(migrate_data.LEGACY_CONFIG_FILES) + 1)
        self.assertIn("saved_variables.cfg", config)


if __name__ == "__main__":
    unittest.main()

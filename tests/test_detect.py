"""Unit tests for parsers, safety guard and manifest (no printer required)."""

import unittest

from q2m import detect, firmware, migration, progress


class ParserTests(unittest.TestCase):
    def test_iso_version_latest_wins(self):
        text = ("[2026-07-08 19:38:58] Add QD_Q2_01.01.02.03\n"
                "stuff\n"
                "2026-08-05 20:38:01: Add QD_Q2_01.01.02.04\n")
        self.assertEqual(detect.parse_iso_version(text), "01.01.02.04")

    def test_iso_version_absent(self):
        self.assertIsNone(detect.parse_iso_version("nothing here"))

    def test_serial_devices(self):
        text = ("usb-Klipper_QIDI_MAIN_V2_1.0.9_570932373534350F35353635-if00\n"
                "usb-Klipper_qidi_qidi-box_v2_1.1.3_510048001251353035323638-if00\n"
                "unrelated-line\n")
        devices = detect.parse_serial_devices(text)
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0]["usb_name"], "QIDI_MAIN_V2")
        self.assertEqual(devices[0]["version"], "1.0.9")
        self.assertEqual(devices[1]["usb_name"], "qidi_qidi-box_v2")
        self.assertEqual(devices[1]["version"], "1.1.3")

    def test_os_release(self):
        info = detect.parse_os_release('PRETTY_NAME="Debian GNU/Linux 11 (bullseye)"\nVERSION_ID="11"\n')
        self.assertEqual(info["PRETTY_NAME"], "Debian GNU/Linux 11 (bullseye)")
        self.assertEqual(info["VERSION_ID"], "11")

    def test_summarize_mcus(self):
        klippy = (
            "MCU 'mcu' config: ADC_MAX=4095 CLOCK_FREQ=168000000 MCU=stm32f407xx ...\n"
            "MCU 'THR' config: CLOCK_FREQ=72000000 MCU=stm32f103xe SERIAL_BAUD=500000 ...\n"
            "MCU 'mcu_box1' config: CLOCK_FREQ=84000000 MCU=stm32f401xc ...\n")
        # Box name spelling varies between enumerations; both must match.
        devices = detect.parse_serial_devices(
            "usb-Klipper_qidi_qidi-box_v2_1.1.3_510048001251353035323638-if00\n"
            "usb-Klipper_QIDI_MAIN_V2_1.0.9_570932373534350F35353635-if00\n")
        report = detect.summarize_mcus(devices, klippy)
        self.assertTrue(report["mainboard"]["overall_ok"])
        self.assertTrue(report["box"]["overall_ok"])
        self.assertFalse(report["toolhead"]["overall_ok"])
        self.assertIn("UART-attached", report["toolhead"]["note"])

    def test_summarize_mcus_rejects_wrong_version(self):
        klippy = ("MCU 'mcu' config: CLOCK_FREQ=168000000 MCU=stm32f407xx\n"
                  "MCU 'THR' config: CLOCK_FREQ=72000000 MCU=stm32f103xe\n"
                  "MCU 'mcu_box1' config: CLOCK_FREQ=84000000 MCU=stm32f401xc\n")
        devices = detect.parse_serial_devices(
            "usb-Klipper_QIDI_BOX_V2_1.2.0_510048001251353035323638-if00\n")
        report = detect.summarize_mcus(devices, klippy)
        self.assertFalse(report["box"]["overall_ok"])
        self.assertFalse(report["box"]["usb_version_matches_baseline"])
        self.assertTrue(report["box"]["type_matches_baseline"])

    def test_parse_klippy_mcu_config(self):
        parsed = detect.parse_klippy_mcu_config(
            "MCU 'THR' config: CLOCK_FREQ=72000000 MCU=stm32f103xe SERIAL_BAUD=500000\n")
        self.assertEqual(parsed["THR"]["mcu"], "stm32f103xe")
        self.assertEqual(parsed["THR"]["clock_mhz"], 72)


class GuardTests(unittest.TestCase):
    def test_rejects_mutations(self):
        for bad in ("rm -rf /", "systemctl start klipper", "echo x > /etc/passwd",
                    "hid-flash /home/mks/klipper.bin /dev/some-boot",
                    "bash -c anything", "sed -i s/a/b/ file", "python3 script.py",
                    "cp a b", "dd if=x of=/dev/mmcblk0"):
            with self.assertRaises(detect.SafetyError, msg=bad):
                detect.guard(bad)

    def test_allows_read_only(self):
        for good in ("cat /etc/os-release", "ls /dev/serial/by-id/",
                     "readlink /home/mks", "df -Pk /home/qidi",
                     "systemctl list-units --type=service --state=running --no-legend",
                     "grep -A3 'mcu THR' /home/qidi/printer_data/config/printer.cfg",
                     "tail -8 /home/qidi/iso_version.txt"):
            detect.guard(good)


class ManifestTests(unittest.TestCase):
    def test_111_entry_is_verified(self):
        entry = firmware.MANIFEST["Q2_V1.1.1.zip"]
        self.assertEqual(len(entry["sha256"]), 64)
        self.assertIn("official", entry["origin"].lower())

    def test_recovery_image_entry_is_verified(self):
        entry = firmware.MANIFEST["KLP_IMG_QD_Q2_V1.0.1_20250505_Release(1).7z"]
        self.assertEqual(entry["sha256"],
                         "3eb6aa08d55054db19a20ef80d85eaf9297efe307ae5cfa7cc7fba4eb2e366e7")


class ProgressTests(unittest.TestCase):
    def test_done_is_idempotent(self):
        import tempfile, pathlib
        with tempfile.TemporaryDirectory() as tmp:
            store = progress.Progress(pathlib.Path(tmp) / "p.json")
            self.assertTrue(store.done("step-a", detail="first"))
            self.assertFalse(store.done("step-a", detail="second"))
            self.assertTrue(store.is_done("step-a"))
            self.assertFalse(store.is_done("step-b"))
            reloaded = progress.Progress(pathlib.Path(tmp) / "p.json")
            self.assertTrue(reloaded.is_done("step-a"))
            self.assertEqual(reloaded.data["steps"]["step-a"]["detail"], "first")


class MigrationPlanTests(unittest.TestCase):
    def _state(self):
        return {
            "firmware": "01.01.02.04", "layout": "q2_112",
            "home": "/home/qidi", "mks_symlink": "/home/qidi",
            "mcus_vs_baseline": {
                "mainboard": {"detected": {"usb": "QIDI_MAIN_V2 1.0.9",
                                           "klippy_type": "stm32f407xx",
                                           "klippy_clock_mhz": 168},
                              "expected": {"fw": "02.01.01.09"}},
                "toolhead": {"detected": {"usb": None, "klippy_type": "stm32f103xe",
                                          "klippy_clock_mhz": 72},
                             "expected": {"fw": "02.02.01.08"}},
                "box": {"detected": {"usb": "QIDI_BOX_V2 1.1.3",
                                     "klippy_type": "stm32f401xc",
                                     "klippy_clock_mhz": 84},
                        "expected": {"fw": "KLP_MCU_MKS_V2_1.1.3"}},
            },
        }

    def test_component_plan_decisions(self):
        rows = migration.build_component_plan(self._state())
        by = {row["component"]: row for row in rows}
        self.assertEqual(len(rows), 4)
        self.assertIn("GESPERRT", by["SOC"]["decision"])
        self.assertIn("DOWNGRADE-FLASH", by["Mainboard"]["decision"])
        self.assertIn("DOWNGRADE-FLASH", by["Toolhead"]["decision"])
        self.assertIn("ÜBERSPRINGEN", by["Box"]["decision"])
        for row in rows:
            self.assertTrue(row["target"], row["component"])
            self.assertTrue(row["target_source"], row["component"])
            self.assertTrue(row["reason"], row["component"])
        self.assertIn("QIDI_MAIN_V2 1.0.9", by["Mainboard"]["actual"])
        self.assertIn("1.1.3", by["Box"]["actual"])
        self.assertIn("1.0.4", by["Mainboard"]["target"])
        self.assertIn("1.0.5", by["Toolhead"]["target"])
        self.assertIn("Identify", by["Mainboard"]["decision"])

    def test_modern_reference_packages_recorded(self):
        for name in ("QD_Q2_01.01.02.04.zip", "QD_Q2_01.01.03.04.zip"):
            entry = firmware.MANIFEST[name]
            self.assertEqual(len(entry["sha256"]), 64)
        self.assertIn("1.0.4", firmware.MANIFEST["Q2_V1.1.1.zip"]["role"])
        self.assertIn("byte-identical", firmware.MANIFEST["Q2_V1.1.1.zip"]["role"])

    def test_component_plan_without_live_state(self):
        rows = migration.build_component_plan(
            {"firmware": "01.01.02.04", "layout": "q2_112", "home": "/home/qidi",
             "mks_symlink": "/home/qidi", "mcus_vs_baseline": {}})
        self.assertEqual(len(rows), 4)

    def test_path_verdict(self):
        verdict = migration.path_verdict()
        for key in ("wlan", "usb_regular", "usb_mandatory", "emergency_emmc",
                    "conclusion"):
            self.assertIn(key, verdict)
        self.assertIn("KEIN vollständiger Wechsel", verdict["wlan"]["verdict"])
        self.assertIn("gesperrt", verdict["conclusion"])


if __name__ == "__main__":
    unittest.main()

"""Tests for the planning-only Qidi Q2 Superuser module."""

import re
import subprocess
import unittest

from q2m import superuser


UPSTREAM = "/var/home/jensh/QIDI-Q2-Research/Qidi-Q2-superuser"


class FakeHost:
    def __init__(self, files):
        self.files = files

    def exists(self, path):
        return path in self.files

    def read_file(self, path):
        return self.files[path]


class SuperuserTests(unittest.TestCase):
    def test_pin_has_short_git_sha_shape(self):
        self.assertRegex(superuser.PINNED_REVISION, r"^[0-9a-f]{7,40}$")
        self.assertEqual(superuser.PINNED_REVISION, "b7d88e7")

    def test_plan_is_ordered_and_complete(self):
        plan = superuser.build_plan()
        self.assertEqual(
            [step["id"] for step in plan],
            [
                "pin-verification",
                "legacy-preflight",
                "option-1",
                "prompt-boundaries",
                "post-install-verification",
                "revert-path",
            ],
        )
        self.assertIn("SHA-256", plan[0]["action"])
        self.assertIn("option 1", plan[2]["action"])
        self.assertIn("aio_config_backup", plan[-1]["action"])

    def test_analysis_matches_pinned_upstream_object(self):
        source = subprocess.run(
            ["git", "-C", UPSTREAM, "show", f"{superuser.PINNED_REVISION}:Q2/aio_menu.sh"],
            check=True,
            text=True,
            capture_output=True,
        ).stdout
        self.assertIn("AIO_VERSION='RC3.04'", source)
        self.assertIn("1) install_bunnybox_helixscreen ;;", source)
        self.assertIn("read -r choice </dev/tty", source)
        self.assertIn("BUNNYBOX_INSTALLER=", source)
        self.assertIn("require_supported_firmware_layout", source)
        self.assertIn('confirm "I understand and wish to continue"', source)
        self.assertIn('confirm "Would you like to disable unnecessary processes? (recommended)"', source)
        self.assertIn('read -r _wizard_done </dev/tty', source)
        self.assertEqual(
            superuser.INSTALLER_ANALYSIS["main_menu"]["function"], "main_loop"
        )
        prompt_names = {prompt["name"] for prompt in superuser.INSTALLER_ANALYSIS["prompts"]}
        self.assertIn("disclaimer", prompt_names)
        self.assertIn("process optimization", prompt_names)
        self.assertTrue(re.search(r"^b7d88e7", superuser.PINNED_REVISION))

    def test_automation_strategies_declare_lab_verifiability(self):
        strategies = superuser.AUTOMATION_STRATEGIES
        self.assertGreaterEqual(len(strategies), 2)
        for strategy in strategies:
            self.assertIn("lab_verifiable", strategy)
            self.assertIsInstance(strategy["lab_verifiable"], bool)
        self.assertFalse(strategies[0]["works_for_this_installer"])

    def test_verify_installation_with_fake_host(self):
        home = "/home/mks"
        config = f"{home}/printer_data/config"
        files = {
            f"{home}/aio_config_backup": "",
            f"{config}/aoi.ini": "[aoi]",
            f"{home}/Happy-Hare": "",
            f"{config}/mmu/mmu_parameters.cfg": "[mmu]",
            f"{home}/helixscreen/config/settings.json": "{}",
            f"{config}/printer.cfg": "[include KAMP/KAMP_Settings.cfg]",
            f"{config}/gcode_macro.cfg": "# BunnyBox",
        }
        results = superuser.verify_installation(FakeHost(files))
        self.assertTrue(all(item["ok"] for item in results))
        files[f"{config}/printer.cfg"] = "[include box.cfg]"
        result_by_name = {item["name"]: item for item in superuser.verify_installation(FakeHost(files))}
        self.assertFalse(result_by_name["BunnyBox printer config"]["ok"])


if __name__ == "__main__":
    unittest.main()


# Inert dialogue only: no installation, hardware, services or network.
# Prompt text is transcribed from the pinned AIO and audited BunnyBox source.
DISCLAIMER = r'''printf '\033[33mI understand and wish to continue [y/N]:\033[0m '
read -r answer </dev/tty || exit 9
printf '\nDISCLAIMER_ANSWER=%s\n' "$answer"
[ "$answer" = y ] || exit 0
'''
MENU = r'''printf 'Qidi Q2 Superuser - AIO Setup Menu (RC3.04)\n'
printf '   1) Install BunnyBox & HelixScreen    (Q2 with Qidi Box)\n'
printf 'Enter selection: '
read -r choice </dev/tty || exit 9
printf '\nCHOICE=%s\n' "$choice"
[ "$choice" = 1 ] || exit 8
'''
BUNNY_PROMPT = r'''printf 'Installing BunnyBox (Happy Hare MMU)\n'
printf 'Do you want to continue? (y/n) '
read -r answer </dev/tty
printf '\nUNEXPECTED_BUNNY_ANSWER=%s\n' "$answer"
'''
PTY_STUB_MENU = '#!/bin/bash\n' + DISCLAIMER + MENU + BUNNY_PROMPT


class PtyDriverTests(unittest.TestCase):
    def _driver(self, script=PTY_STUB_MENU, timeout=0.5):
        import tempfile
        from pathlib import Path
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        stub = Path(directory.name) / 'stub-menu.sh'
        stub.write_text(script)
        driver = superuser.InstallerPtyDriver(['bash', str(stub)], timeout=timeout)
        # Emergency cleanup also keeps the RED reproduction contained.
        def cleanup():
            import os, signal
            if driver.process is not None:
                try:
                    os.killpg(driver.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                driver.process.wait(timeout=2)
            if driver.master is not None:
                try:
                    os.close(driver.master)
                except OSError:
                    pass
        self.addCleanup(cleanup)
        return driver

    def test_actual_disclaimer_first_sequence_and_bunnybox_handoff(self):
        driver = self._driver()
        # This is explicitly LAB dialogue, not production installer approval.
        # Also reproduces the old driver's real wrong-order timeout before
        # the lab-only entry point exists (no installer is ever invoked).
        expect = driver.expect
        driver.expect = lambda pattern, timeout=None: expect(pattern, timeout=0.5)
        try:
            result = getattr(driver, 'drive_lab_option_1', driver.drive_option_1)()
        except TimeoutError as error:
            self.fail(f'disclaimer-first inert dialogue was not driven: {error}')
        self.assertEqual(result['status'], 'handoff')
        self.assertEqual(result['boundary'], 'bunnybox-dialog')
        self.assertEqual(b''.join(v for k, v in driver.transcript if k == 'send'), b'y\n1\n')
        received = b''.join(v for k, v in driver.transcript if k == 'recv')
        self.assertIn(b'DISCLAIMER_ANSWER=y', received)
        self.assertIn(b'CHOICE=1', received)
        self.assertNotIn(b'UNEXPECTED_BUNNY_ANSWER=', received)
        self.assertIsNone(driver.master)
        self.assertIsNotNone(driver.process.returncode)

    def test_unknown_and_conditional_prompts_never_get_an_answer(self):
        prompts = [
            ('Installing BunnyBox banner only\\nUnexpected policy [y/N]: ', 'unknown-dialog'),
            ('Existing Happy Hare: upgrade or fresh? ', 'happy-hare-policy'),
            ('Remove stale artifacts [y/N]: ', 'stale-cleanup'),
            ('HelixScreen: complete the physical startup wizard [y/N]: ', 'helixscreen-wizard'),
            ('Select serial port: ', 'serial-selection'),
            ('Select config: ', 'configuration'),
            ('Select sensor: ', 'sensor-selection'),
        ]
        for prompt, boundary in prompts:
            with self.subTest(boundary=boundary):
                script = '#!/bin/bash\n' + DISCLAIMER + MENU
                script += "printf '%s' " + __import__('shlex').quote(prompt) + '\n'
                script += 'read -r answer </dev/tty\nprintf "UNEXPECTED=%s" "$answer"\n'
                driver = self._driver(script, timeout=0.15)
                result = driver.drive_lab_option_1()
                self.assertEqual((result['status'], result['boundary']), ('handoff', boundary))
                self.assertEqual(b''.join(v for k, v in driver.transcript if k == 'send'), b'y\n1\n')
                self.assertIsNone(driver.master)
                assert driver.process is not None
                self.assertIsNotNone(driver.process.returncode)

        # A banner mentioning disclaimer/BunnyBox/option is not a prompt.
        driver = self._driver('#!/bin/bash\n'
                              'printf "Disclaimer BunnyBox option install\\nUnknown [y/N]: "\n'
                              'read -r answer </dev/tty\n', timeout=0.1)
        result = driver.drive_lab_option_1()
        self.assertEqual((result['status'], result['stage']), ('timeout', 'disclaimer'))
        self.assertFalse(any(k == 'send' for k, _ in driver.transcript))
        self.assertIsNone(driver.master)

    def test_menu_return_and_zero_exit_are_not_installation_success(self):
        for tail, status in [(MENU, 'menu-returned'), ('exit 0\n', 'incomplete')]:
            with self.subTest(status=status):
                driver = self._driver('#!/bin/bash\n' + DISCLAIMER + MENU + tail, timeout=0.15)
                result = driver.drive_lab_option_1()
                self.assertEqual(result['status'], status)
                self.assertFalse(result['complete'])
                self.assertEqual(b''.join(v for k, v in driver.transcript if k == 'send'), b'y\n1\n')
                self.assertIsNone(driver.master)
                assert driver.process is not None
                self.assertIsNotNone(driver.process.returncode)

    def test_timeout_kills_term_ignoring_process_group(self):
        import os, time
        script = '#!/bin/bash\n' + DISCLAIMER + MENU + r'''
trap '' TERM HUP
bash -c 'trap "" TERM HUP; while :; do sleep 0.02; done' &
printf 'CHILD_PID=%s\n' "$!"
wait
'''
        driver = self._driver(script, timeout=0.1)
        started = time.monotonic()
        result = driver.drive_lab_option_1()
        self.assertEqual(result['status'], 'timeout')
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertIsNone(driver.master)
        assert driver.process is not None
        self.assertIsNotNone(driver.process.returncode)
        output = b''.join(v for k, v in driver.transcript if k == 'recv')
        match = re.search(rb'CHILD_PID=(\d+)', output)
        assert match is not None
        child = int(match.group(1))
        from pathlib import Path
        for _ in range(50):
            try:
                state = Path(f'/proc/{child}/stat').read_text().split(') ', 1)[1][0]
            except FileNotFoundError:
                break
            if state == 'Z':
                break
            time.sleep(0.01)
        else:
            self.fail(f'child {child} still running after group cleanup')

    def test_popen_failure_closes_both_pty_descriptors(self):
        import os, pty
        from unittest.mock import patch
        driver = self._driver()
        with self.assertRaisesRegex(RuntimeError, 'gate CLOSED'):
            driver.drive_option_1()
        self.assertIsNone(driver.process)
        descriptors = pty.openpty()
        with patch('pty.openpty', return_value=descriptors), patch(
                'subprocess.Popen', side_effect=OSError('inert spawn failure')):
            with self.assertRaises(OSError):
                driver.start()
        for descriptor in descriptors:
            with self.assertRaises(OSError):
                os.fstat(descriptor)
        self.assertIsNone(driver.master)
        self.assertIsNone(driver.process)

    def test_stdin_piping_cannot_answer_dev_tty(self):
        driver = self._driver()
        result = subprocess.run(driver.command, input=b'y\n1\n',
                                capture_output=True, timeout=2, start_new_session=True)
        self.assertNotIn(b'CHOICE=1', result.stdout)


class InstallerSnapshotTests(unittest.TestCase):
    def test_snapshot_installer_audited_hash(self):
        from q2m import superuser
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            # an installer file whose hash is in AUDITED_BUNNYBOX
            import hashlib
            for digest, label in superuser.AUDITED_BUNNYBOX.items():
                # construct a file that hashes to the audited digest by
                # using the REAL audited installer content when available
                source = Path("/var/home/jensh/QIDI-Q2-Research/"
                              "Camden-Winder-Bunny-Box/Q2/install-bb-q2.sh")
                if source.exists():
                    real = hashlib.sha256(source.read_bytes()).hexdigest()
                    if real == digest:
                        target = tmp / "install-bb-q2.sh"
                        target.write_bytes(source.read_bytes())
                        result = superuser.snapshot_installer(
                            target.as_uri())
                        self.assertEqual(result["status"], "audited",
                                         result)
                        self.assertEqual(result["sha256"], digest)
                        self.assertIn("q2-112-cold-profile",
                                      result["audited_as"])
                        return
            self.skipTest("audited installer file not available locally")

    def test_snapshot_installer_flags_unaudited(self):
        from q2m import superuser
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            unknown = tmp / "install-bb-q2.sh"
            unknown.write_bytes(b"#!/bin/bash\n# some NEW upstream stand\n")
            result = superuser.snapshot_installer(unknown.as_uri())
            self.assertEqual(result["status"], "unaudited")
            self.assertIsNone(result["audited_as"])
            self.assertTrue(result["sha256"])

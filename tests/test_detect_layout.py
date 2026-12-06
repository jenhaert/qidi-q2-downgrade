"""Fixture-only read-only diagnostics: no SSH subprocess or printer access."""
import unittest
from unittest import mock
from q2m import detect

KLIPPY = ("MCU 'mcu' config: CLOCK_FREQ=168000000 MCU=stm32f407xx\n"
          "MCU 'THR' config: CLOCK_FREQ=72000000 MCU=stm32f103xe\n"
          "MCU 'mcu_box1' config: CLOCK_FREQ=84000000 MCU=stm32f401xc\n")
USB = ("usb-Klipper_QIDI_MAIN_V2_1.0.9_570932373534350F35353635-if00\n"
       "usb-Klipper_QIDI_BOX_V2_1.1.3_510048001251353035323638-if00\n")

class FakeSshProbe:
    def __init__(self, *, dirs=(), link=None, sandbox=False, missing=()):
        self.dirs, self.link, self.sandbox = set(dirs), link, sandbox
        self.missing, self.commands = set(missing), []
    def master_running(self):
        return True
    def try_run(self, command, timeout=25):
        detect.guard(command)
        self.commands.append(command)
        if command in self.missing:
            return 1, '', 'fixture missing'
        if command == 'readlink /home/mks':
            return (0, self.link + '\n', '') if self.link is not None else (1, '', '')
        if command == 'test -L /home/mks':
            return (0 if self.link is not None else 1), '', ''
        if command == 'test -e /root/q2_migration_backup -o -L /root/q2_migration_backup':
            return (0 if self.sandbox else 1), '', ''
        if command.startswith('test -e /home/'):
            path = command.split()[2]
            return (0 if path in self.dirs or (path == '/home/mks' and self.link is not None) else 1), '', ''
        if command.startswith('test -d '):
            path = command.split()[2]
            return (0 if path in self.dirs else 1), '', ''
        if command.startswith('tail -8 '):
            path = command.split()[2]
            if path.rsplit('/', 1)[0] not in self.dirs:
                raise AssertionError('read from non-existent fixture home: ' + path)
            return 0, 'Add QD_Q2_01.01.02.04\n', ''
        if command == 'ls /dev/serial/by-id/': return 0, USB, ''
        if command.startswith('grep -h '):
            name = command.split("MCU '")[1].split("'", 1)[0]
            return 0, next(x for x in KLIPPY.splitlines(True) if "MCU '"+name+"'" in x), ''
        if command == 'cat /etc/os-release': return 0, 'PRETTY_NAME="Fixture OS"\n', ''
        if command == 'uname -m': return 0, 'fixture-arch\n', ''
        if command.startswith('df -Pk '): return 0, 'Filesystem 1024-blocks Used Available Use% Mounted\nfixture 100 20 80 20% /\n', ''
        return 0, '', ''
    def run(self, command, timeout=25):
        rc, out, err = self.try_run(command, timeout)
        if rc: raise RuntimeError(err)
        return out

class ProbeLayoutTests(unittest.TestCase):
    def collect(self, **kw):
        fake = FakeSshProbe(**kw)
        with mock.patch.object(detect, 'SshProbe', return_value=fake):
            return detect.probe(), fake
    def test_modern_layout_before_iso(self):
        state, fake = self.collect(dirs=['/home/qidi'], link='/home/qidi')
        self.assertEqual(state['layout'], 'q2_112')
        self.assertEqual(state['iso_source'], '/home/qidi/iso_version.txt')
        self.assertLess(fake.commands.index('readlink /home/mks'), fake.commands.index('tail -8 /home/qidi/iso_version.txt'))
    def test_legacy_without_qidi(self):
        state, fake = self.collect(dirs=['/home/mks'])
        self.assertEqual(state['layout'], 'legacy_mks')
        self.assertEqual(state['iso_source'], '/home/mks/iso_version.txt')
        self.assertFalse(any('/home/qidi/iso_version' in x for x in fake.commands))
        self.assertEqual(state['mcus_vs_baseline']['mainboard']['expected']['fw'], 'KLP_MCU_MAIN_V2_1.0.4')
    def test_sandbox_partial_is_not_legacy(self):
        state, _ = self.collect(dirs=['/root/q2_migration_backup/qidi'], link='/home/qidi', sandbox=True)
        self.assertEqual(state['layout'], 'in_progress')
        self.assertEqual(state['iso_source'], '/root/q2_migration_backup/qidi/iso_version.txt')
        self.assertEqual(state['iso_status'], 'snapshot')
        self.assertIsNone(state['firmware'])
        self.assertIsNone(state['mcus_vs_baseline']['toolhead']['expected']['fw'])
    def test_mixed_and_broken_link_are_not_modern_or_legacy(self):
        for kw in [dict(dirs=['/home/mks', '/home/qidi']), dict(link='/home/qidi'),
                   dict(dirs=['/home/qidi'], link='/other/qidi'), dict(dirs=['/home/qidi'])]:
            with self.subTest(kw=kw):
                state, fake = self.collect(**kw)
                self.assertEqual(state['layout'], 'mixed')
                self.assertIsNone(state['home'])
                self.assertIsNone(state['firmware'])
                self.assertIsNone(state['iso_source'])
                self.assertFalse(any(x.startswith('tail -8 ') for x in fake.commands))
    def test_unknown_and_missing_iso_are_explicit(self):
        state, _ = self.collect()
        self.assertEqual(state['layout'], 'unknown')
        self.assertEqual(state['iso_status'], 'unknown')
        state, _ = self.collect(dirs=['/home/mks'], missing=['tail -8 /home/mks/iso_version.txt'])
        self.assertIsNone(state['firmware'])
        self.assertEqual(state['iso_status'], 'unknown')
    def test_inaccessible_sandbox_parent_is_unknown_not_legacy(self):
        state, _ = self.collect(dirs=['/home/mks'], missing=['test -x /root'])
        self.assertEqual(state['layout'], 'unknown')
        self.assertIsNone(state['firmware'])
        self.assertIsNone(state['layout_evidence']['sandbox'])

    def test_missing_log_and_usb_do_not_abort_or_pass(self):
        missing = ['ls /dev/serial/by-id/'] + [f'grep -h -m1 "MCU \'{name}\' config" /home/qidi/printer_data/logs/klippy.log' for name in detect.KLIPPY_MCU_NAMES.values()]
        state, _ = self.collect(dirs=['/home/qidi'], link='/home/qidi', missing=missing)
        self.assertEqual(state['serial_devices'], [])
        self.assertIsNone(state['klippy_mcu_config_raw'])
        self.assertFalse(any(x['overall_ok'] for x in state['mcus_vs_baseline'].values()))

class HonestMCUTests(unittest.TestCase):
    def test_uart_type_is_not_firmware_proof(self):
        report = detect.summarize_mcus(detect.parse_serial_devices(USB), KLIPPY)
        thr = report['toolhead']
        self.assertTrue(thr['type_matches_baseline'])
        self.assertFalse(thr['overall_ok'])
        self.assertEqual(thr['firmware_status'], 'UNKNOWN')
        self.assertIsNone(thr['detected']['firmware_version'])
        self.assertIn('Identify', thr['note'])
    def test_missing_usb_never_passes(self):
        report = detect.summarize_mcus([], KLIPPY)
        for role in ['mainboard', 'box']:
            self.assertFalse(report[role]['overall_ok'])
            self.assertEqual(report[role]['firmware_status'], 'UNKNOWN')
    def test_layout_selects_target_not_detected_version(self):
        legacy_usb = detect.parse_serial_devices(USB.replace('1.0.9', '1.0.4'))
        legacy = detect.summarize_mcus(legacy_usb, KLIPPY, layout='legacy_mks')
        self.assertTrue(legacy['mainboard']['overall_ok'])
        self.assertEqual(legacy['toolhead']['expected']['fw'], 'KLP_MCU_THR_V2_1.0.5')
        self.assertFalse(detect.summarize_mcus(legacy_usb, KLIPPY)['mainboard']['overall_ok'])
        unknown = detect.summarize_mcus(legacy_usb, KLIPPY, layout='in_progress')
        self.assertFalse(any(x['overall_ok'] for x in unknown.values()))
        self.assertIsNone(unknown['mainboard']['expected']['fw'])

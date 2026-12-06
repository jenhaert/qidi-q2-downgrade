"""Operator parser semantics; all device operations stay in the lab."""
import contextlib
import io
import unittest
from unittest import mock
from q2m import cli


class CliFlagOrderTests(unittest.TestCase):
    def test_prefix_suffix_and_mixed_preserve_bool_string_and_verbose(self):
        flags = ['--approve', '--lab-root', '/fixture', '--host', 'operator@invalid',
                 '--socket', '/fixture.sock', '--ssh-user', 'operator',
                 '--legacy-tree', '/legacy', '--database', '/database',
                 '--mcu-fw', '/main.bin', '--thr-fw', '/thr.bin',
                 '--systemctl', 'inert-control', '--verbose']
        for argv in (flags + ['run'], ['run'] + flags,
                     flags[:5] + ['run'] + flags[5:]):
            with self.subTest(argv=argv), mock.patch('q2m.cli.cmd_run', return_value=17) as dispatch:
                self.assertEqual(cli.main(argv), 17)
                args = dispatch.call_args.args[0]
                self.assertTrue(args.approve)
                self.assertTrue(args.verbose)
                self.assertFalse(args.ssh)
                for name, value in {'lab_root': '/fixture', 'host': 'operator@invalid',
                                    'socket': '/fixture.sock', 'ssh_user': 'operator',
                                    'legacy_tree': '/legacy', 'database': '/database',
                                    'mcu_fw': '/main.bin', 'thr_fw': '/thr.bin',
                                    'systemctl': 'inert-control'}.items():
                    self.assertEqual(getattr(args, name), value, name)

    def test_explicit_suffix_value_wins_without_resetting_prefix_bools(self):
        with mock.patch('q2m.cli.cmd_run', return_value=0) as dispatch:
            self.assertEqual(cli.main(['--host', 'prefix', '--approve', '-v',
                                       'run', '--host', 'suffix', '--lab-root', '/fixture']), 0)
            args = dispatch.call_args.args[0]
            self.assertEqual(args.host, 'suffix')
            self.assertTrue(args.approve)
            self.assertTrue(args.verbose)

    def test_readonly_subcommands_accept_common_suffix_flags(self):
        for mode, tail, handler in [('detect', ['--json'], 'cmd_detect'),
                                    ('doctor', [], 'cmd_doctor'),
                                    ('firmware', ['list'], 'cmd_firmware')]:
            with self.subTest(mode=mode), mock.patch('q2m.cli.' + handler, return_value=0) as dispatch:
                self.assertEqual(cli.main([mode] + tail + ['--host', 'invalid', '-v']), 0)
                self.assertEqual(dispatch.call_args.args[0].host, 'invalid')
                self.assertTrue(dispatch.call_args.args[0].verbose)

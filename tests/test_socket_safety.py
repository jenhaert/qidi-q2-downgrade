"""Pure argv/model regressions; every SSH subprocess is mocked, never executed."""
import subprocess
import unittest
from unittest import mock
from q2m.detect import SshProbe, DEFAULT_HOST
from q2m.host import HostConnectionError
from q2m.ssh_host import SSHHost

SOCKET = '/missing-lab-fixture/master.sock'

def assert_socket_only(test, argv):
    test.assertEqual(argv[argv.index('-F') + 1], 'none')
    test.assertIn('ControlMaster=no', argv)
    test.assertIn('ProxyCommand=/bin/false', argv)
    test.assertIn('IdentityAgent=none', argv)
    test.assertEqual(argv[argv.index('-S') + 1], SOCKET)

class TargetTests(unittest.TestCase):
    def test_default_user_at_host_not_duplicated(self):
        host = SSHHost(DEFAULT_HOST, socket=SOCKET)
        self.assertEqual(host._base_argv()[-1], DEFAULT_HOST)
        self.assertEqual(host.target, DEFAULT_HOST)
    def test_explicit_user_and_literal_case_preserved(self):
        for target, user, expected in [('Admin@Example.TEST', None, 'Admin@Example.TEST'),
                                       ('Example.TEST', 'Admin', 'Admin@Example.TEST'),
                                       ('mks@Example.TEST', 'mks', 'mks@Example.TEST'),
                                       ('2001:db8::1', None, 'mks@2001:db8::1')]:
            with self.subTest(target=target):
                kw = {} if user is None else {'user': user}
                self.assertEqual(SSHHost(target, socket=SOCKET, **kw)._base_argv()[-1], expected)
        self.assertEqual(SshProbe('Admin@Example.TEST', SOCKET).host, 'Admin@Example.TEST')
    def test_conflicting_user_rejected_without_subprocess(self):
        with mock.patch('subprocess.run') as run:
            with self.assertRaises(ValueError):
                SSHHost('root@host', user='mks', socket=SOCKET)
            run.assert_not_called()
    def test_malformed_targets_never_repaired(self):
        for target in ['', ' mks@host', 'mks@host ', 'mks@@host', '@host', 'mks@',
                       '-oProxyCommand=anything', 'host\nother', 'ssh://host',
                       'host;id', 'host/path', 'mks@host:22', 'host..invalid', 'host%h']:
            with self.subTest(target=target), mock.patch('subprocess.run') as run:
                for factory in [lambda: SSHHost(target, socket=SOCKET),
                                lambda: SshProbe(target, SOCKET)]:
                    with self.assertRaises(ValueError): factory()
                run.assert_not_called()
    def test_malformed_sockets_rejected_before_subprocess(self):
        for path in ['', 'none', 'relative.sock', '/tmp/%h.sock', '/tmp/${HOME}.sock',
                     '/tmp/x\n', '/tmp/../x.sock', '/', '/tmp/x/', '~/.ssh/./master.sock', '~/.ssh/master.sock/']:
            with self.subTest(path=path), mock.patch('subprocess.run') as run:
                with self.assertRaises(ValueError): SSHHost('host', socket=path)
                with self.assertRaises(ValueError): SshProbe('host', path)
                run.assert_not_called()
        with self.assertRaises(ValueError): SshProbe('host', None)  # type: ignore[arg-type]

class SocketOnlyTests(unittest.TestCase):
    def test_sshhost_missing_and_dead_master_model_no_new_connection(self):
        # A model, NOT execution of OpenSSH: reject argv lacking the fallback blocker.
        for error in [b'Control socket connect: No such file', b'Connection refused']:
            calls = []
            def disconnected(argv, **kwargs):
                assert_socket_only(self, argv)
                calls.append(argv)
                return subprocess.CompletedProcess(argv, 255, b'', error)
            with mock.patch('subprocess.run', side_effect=disconnected):
                with self.assertRaises(HostConnectionError):
                    SSHHost('host', socket=SOCKET)._run('test -e /fixture')
            self.assertEqual(len(calls), 1)
    def test_probe_master_disappears_between_check_and_command(self):
        calls = []
        def race(argv, **kwargs):
            assert_socket_only(self, argv)
            calls.append(argv)
            if '-O' in argv:
                return subprocess.CompletedProcess(argv, 0, '', 'Master running (pid=123)')
            return subprocess.CompletedProcess(argv, 255, '', 'fixture master disappeared')
        probe = SshProbe('host', SOCKET)
        with mock.patch('subprocess.run', side_effect=race):
            self.assertTrue(probe.master_running())
            with self.assertRaises(RuntimeError): probe.run('cat /etc/os-release')
        self.assertEqual(len(calls), 2)
    def test_probe_nonzero_master_check_cannot_be_forged_by_message(self):
        with mock.patch('subprocess.run', return_value=subprocess.CompletedProcess([], 255, '', 'Master running')):
            self.assertFalse(SshProbe('host', SOCKET).master_running())
    def test_tar_transport_is_also_socket_only(self):
        def fake(argv, **kw):
            if argv[0] == 'tar': return subprocess.CompletedProcess(argv, 0, b'inert', b'')
            assert_socket_only(self, argv)
            return subprocess.CompletedProcess(argv, 255, b'', b'fixture missing master')
        with mock.patch('subprocess.run', side_effect=fake):
            with self.assertRaises(HostConnectionError):
                SSHHost('host', socket=SOCKET).copy_tree('/fixture', '/remote-fixture')
    def test_lab_key_mode_remains_separate_primitives_only(self):
        argv = SSHHost('127.0.0.1', socket=None, identity='/fixture/key', user='root', port=2223)._base_argv()
        self.assertIn('/fixture/key', argv)
        self.assertNotIn('ProxyCommand=/bin/false', argv)
        self.assertNotIn('-S', argv)

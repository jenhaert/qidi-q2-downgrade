"""Fail-closed production dispatch; no real target is contacted."""
import contextlib
import io
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest import mock
from q2m import cli, migrate
from q2m.host import LocalHost
from q2m.progress import Progress
from q2m.ssh_host import SSHHost
from test_migrate_engine import EngineTestBase


class ProductionGateTests(unittest.TestCase):
    def test_cli_dispatch_blocks_ssh_before_any_setup(self):
        for mode in ('run', 'finalize', 'restore'):
            for extra in ([], ['--lab-root', '/ignored-lab-root']):
                argv = ['--ssh', '--approve'] + extra + [mode]
                with self.subTest(argv=argv), contextlib.redirect_stdout(io.StringIO()) as out, \
                        mock.patch('q2m.cli._build_refs', side_effect=AssertionError('reference validation reached')) as refs, \
                        mock.patch('q2m.cli._make_ssh_host', side_effect=AssertionError('SSH construction reached')) as host, \
                        mock.patch('q2m.ssh_host.SSHHost.__init__', side_effect=AssertionError('SSH init reached')) as init, \
                        mock.patch('q2m.progress.Progress', side_effect=AssertionError('journal reached')) as journal:
                    self.assertEqual(cli.main(argv), 3)
                    self.assertIn('PRODUCTION WRITES BLOCKED', out.getvalue())
                    for forbidden in (refs, host, init, journal):
                        forbidden.assert_not_called()

    def test_cli_suffix_and_mixed_flags_dispatch_to_gate_before_setup(self):
        for mode in ('run', 'finalize', 'restore'):
            for argv in ([mode, '--ssh', '--approve'],
                         [mode, '--ssh', '--approve', '--lab-root', '/ignored'],
                         ['--ssh', mode, '--approve', '--lab-root', '/ignored'],
                         ['--approve', '--lab-root', '/ignored', mode, '--ssh']):
                with self.subTest(argv=argv), contextlib.redirect_stdout(io.StringIO()) as out, \
                        contextlib.redirect_stderr(io.StringIO()), \
                        mock.patch('q2m.cli._build_refs', side_effect=AssertionError('refs reached')) as refs, \
                        mock.patch('q2m.cli._make_ssh_host', side_effect=AssertionError('SSH reached')) as host, \
                        mock.patch('q2m.progress.Progress', side_effect=AssertionError('journal reached')) as journal:
                    self.assertEqual(cli.main(argv), 3)
                    self.assertIn('PRODUCTION WRITES BLOCKED', out.getvalue())
                    for forbidden in (refs, host, journal):
                        forbidden.assert_not_called()

    def test_direct_engine_rejects_ssh_before_refs(self):
        class PretendProductionFlasher(migrate.SimulatedFlasher):
            production_ready = True
        for flasher in (migrate.SimulatedFlasher(), PretendProductionFlasher(), object()):
            with self.subTest(flasher=type(flasher).__name__), \
                    mock.patch.object(SSHHost, '_run', side_effect=AssertionError('SSH reached')) as remote:
                host = SSHHost('must-not-connect.invalid')
                refs = mock.MagicMock()
                refs.keys.side_effect = AssertionError('refs reached')
                with self.assertRaisesRegex(RuntimeError, 'PRODUCTION WRITES BLOCKED'):
                    migrate.MigrationEngine(host, flasher, mock.Mock(), refs)
                remote.assert_not_called()

    def test_direct_engine_rejects_unrooted_and_unknown_hosts(self):
        for host in (LocalHost(), LocalHost(root='/home/..'), object()):
            with self.subTest(host=host), self.assertRaisesRegex(RuntimeError, 'PRODUCTION WRITES BLOCKED'):
                migrate.MigrationEngine(host, migrate.SimulatedFlasher(), mock.Mock(), {})

    def test_rebound_host_is_rechecked_before_mutating_entrypoints(self):
        with tempfile.TemporaryDirectory() as root:
            for method in ('run', 'finalize', 'restore_modern'):
                with self.subTest(method=method):
                    journal = mock.Mock()
                    engine = migrate.MigrationEngine(LocalHost(root=root), migrate.SimulatedFlasher(), journal, {})
                    engine.host = SSHHost('must-not-connect.invalid')
                    with mock.patch.object(SSHHost, '_run', side_effect=AssertionError('SSH reached')) as remote:
                        with self.assertRaisesRegex(RuntimeError, 'PRODUCTION WRITES BLOCKED'):
                            getattr(engine, method)()
                        remote.assert_not_called()
                    self.assertEqual(journal.mock_calls, [])

    def test_json_package_mutators_reject_non_lab_before_host_primitives(self):
        class PretendLabHost(LocalHost):
            production_ready = True
        with tempfile.TemporaryDirectory() as root:
            for host in (SSHHost('must-not-connect.invalid'), LocalHost(),
                         PretendLabHost(root=root)):
                for method, args in (('install_package', ('qidi-q2-system', '1.1.1')),
                                     ('remove_package', ('qd-q2-system',)),
                                     ('_save_package_state', ({'packages': {}},))):
                    with self.subTest(host=type(host).__name__, method=method), \
                            mock.patch.object(host, 'exists', return_value=False) as exists, \
                            mock.patch.object(host, 'read_file') as read, \
                            mock.patch.object(host, 'write_file') as write, \
                            mock.patch.object(SSHHost, '_run', side_effect=AssertionError('SSH reached')) as remote:
                        with self.assertRaisesRegex(RuntimeError, 'PRODUCTION WRITES BLOCKED'):
                            getattr(host, method)(*args)
                        for forbidden in (exists, read, write, remote):
                            forbidden.assert_not_called()

    def test_lab_cli_run_and_finalize_remain_available(self):
        fixture = EngineTestBase()
        fixture.setUp()
        self.addCleanup(shutil.rmtree, fixture.tmp)
        argv = ['--approve', '--lab-root', str(fixture.root), '--systemctl',
                ' '.join(fixture.host.systemctl_cmd)]
        original_engine = migrate.MigrationEngine
        engines = []
        def record_engine(*args, **kwargs):
            engine = original_engine(*args, **kwargs)
            engines.append(engine)
            return engine
        with mock.patch('q2m.cli._build_refs', return_value=fixture._refs_dict()), \
                mock.patch('q2m.migrate.MigrationEngine', side_effect=record_engine), \
                mock.patch('q2m.cli._make_ssh_host', side_effect=AssertionError('SSH reached')) as ssh, \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(argv + ['run']), 0)
            # CLI's fresh default simulator is NOT persistent device evidence.
            self.assertEqual(cli.main(argv + ['finalize']), 4)
            self.assertIn('DIAGNOSE ANGEHALTEN', out.getvalue())
            self.assertIn('acceptance', out.getvalue())
            self.assertTrue(fixture.host.exists(migrate.SANDBOX))
            ssh.assert_not_called()
        # Exercise the unchanged dispatch with fresh adapters reading the same
        # durable model. Do not patch simulator identity/version semantics.
        import copy
        baseline = copy.deepcopy(engines[0].flasher.state)
        def persistent_engine(host, ignored_reset_adapter, progress, refs):
            return original_engine(host, migrate.SimulatedFlasher(state=copy.deepcopy(baseline)), progress, refs)
        with mock.patch('q2m.cli._build_refs', return_value=fixture._refs_dict()), \
                mock.patch('q2m.migrate.MigrationEngine', side_effect=persistent_engine), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(argv + ['finalize']), 4)
            self.assertIn('DIAGNOSE ANGEHALTEN', out.getvalue())
            self.assertIn('acceptance', out.getvalue())
        journal = Progress(fixture.root / 'q2m-progress.json')
        self.assertFalse(journal.is_done('finalized'))
        self.assertTrue(fixture.host.exists(migrate.SANDBOX))

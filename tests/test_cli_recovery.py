"""LAB-only operator recovery, using real engine/snapshot/adapter boundaries."""
import contextlib
import io
from pathlib import Path
from unittest import mock

from q2m import cli, migrate
from q2m.progress import JournalError, Progress
from test_migrate_engine import EngineTestBase


class CliRecoveryTests(EngineTestBase):
    def argv(self, mode):
        return [mode, '--approve', '--lab-root', str(self.root),
                '--systemctl', ' '.join(self.host.systemctl_cmd)]

    def dispatch(self, mode, *, persistent=False):
        original = migrate.MigrationEngine
        def factory(host, reset_adapter, journal, refs):
            # Boundary control ONLY in tests: carry the actual prior device
            # instance, never construct state from a progress document.
            return original(host, self.flasher, journal, refs)
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch('q2m.cli._build_refs', return_value=self._refs_dict()))
            if persistent:
                stack.enter_context(mock.patch('q2m.migrate.MigrationEngine', side_effect=factory))
            out = stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
            status = cli.main(self.argv(mode))
        return status, out.getvalue()

    def journal(self):
        return Progress(self.root / 'q2m-progress.json')

    def assert_recovery_retained(self):
        self.assertTrue(self.host.exists(migrate.SANDBOX + '/qidi'))
        self.assertTrue(self.host.exists(migrate.SANDBOX + '/baseline.json'))
        self.assertFalse(self.journal().is_done('restored'))
        self.assertFalse(self.journal().is_done('finalized'))

    def test_restore_requires_approval_before_setup(self):
        with mock.patch('q2m.cli._build_refs', side_effect=AssertionError('refs reached')), \
                mock.patch('q2m.progress.Progress', side_effect=AssertionError('journal reached')), \
                contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(['restore', '--lab-root', str(self.root)]), 3)
            self.assertEqual(cli.main(['restore', '--approve']), 3)

    def test_restore_common_flags_prefix_suffix_and_mixed(self):
        flags = ['--approve', '--lab-root', str(self.root), '--systemctl', 'inert-control', '-v']
        for argv in (flags + ['restore'], ['restore'] + flags,
                     flags[:3] + ['restore'] + flags[3:]):
            with self.subTest(argv=argv), mock.patch('q2m.cli.cmd_restore', return_value=19, create=True) as handler:
                self.assertEqual(cli.main(argv), 19)
                args = handler.call_args.args[0]
                self.assertTrue(args.approve)
                self.assertTrue(args.verbose)
                self.assertFalse(args.ssh)
                self.assertEqual(args.lab_root, str(self.root))
                self.assertEqual(args.systemctl, 'inert-control')

    def test_actual_restore_after_full_cli_run_with_carried_device_instance(self):
        status, _ = self.dispatch('run', persistent=True)
        self.assertEqual(status, 0)
        self.assertEqual(self.flasher.version('mainboard'), migrate.MCU_TARGETS['mainboard'])
        self.assertEqual(self.flasher.version('toolhead'), migrate.MCU_TARGETS['toolhead'])
        with mock.patch.object(migrate.MigrationEngine, 'restore_modern', autospec=True,
                               side_effect=migrate.MigrationEngine.restore_modern) as restore:
            status, out = self.dispatch('restore', persistent=True)
            restore.assert_called_once()
        self.assertEqual(status, 0, out)
        self.assertIn('restored', out)
        self.assertTrue(self.journal().is_done('restored'))
        self.assertTrue(self.host.is_symlink('/home/mks'))
        self.assertIn('01.01.02.04', self.host.read_text('/home/qidi/iso_version.txt'))
        self.assertEqual(self.host.service_active('klipper'), 'active')
        self.assertEqual(self.host.service_enabled('qidi-tuning'), 'enabled')
        self.assertEqual([role for role, _ in self.flasher.flash_log],
                         ['mainboard', 'toolhead', 'mainboard', 'toolhead'])
        self.assertEqual(self.flasher.bootloader_writes, 0)
        for role, version in migrate.MCU_BASELINE.items():
            self.assertEqual(migrate.MigrationEngine._canonical_version(role, self.flasher.version(role)),
                             migrate.MigrationEngine._canonical_version(role, version))
        self.assertTrue(self.host.exists(migrate.SANDBOX + '/baseline.json'))
        self.assertTrue(self.host.exists(migrate.SANDBOX + '/qidi'))

    def test_reset_model_refused_after_flash_without_touching_target(self):
        self.assertEqual(self.dispatch('run')[0], 0)
        before = self.state_path.read_bytes()
        baseline = Path(self.host.abs(migrate.SANDBOX + '/baseline.json')).read_bytes()
        status, out = self.dispatch('restore')
        self.assertEqual(status, 4, out)
        self.assertIn('reset', out.lower())
        self.assertIn('DIAGNOSE ANGEHALTEN', out)
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assertEqual(Path(self.host.abs(migrate.SANDBOX + '/baseline.json')).read_bytes(), baseline)
        self.assertTrue(self.host.is_dir('/home/mks'))
        self.assertFalse(self.host.is_symlink('/home/mks'))
        self.assertFalse(self.host.exists('/home/qidi'))
        self.assert_recovery_retained()

    def test_reset_model_refused_on_flash_intent_before_done_or_identify(self):
        engine = migrate.MigrationEngine(self.host, self.flasher, self.journal(), self._refs_dict())
        self.assertEqual(engine.run(until='mcu_flash')['status'], 'interrupted')
        original = self.flasher.flash
        original_version = self.flasher.version
        def applied_then_lost(role, expected_sha256, target_version=None):
            original(role, expected_sha256, target_version)
            self.flasher.version = mock.Mock(side_effect=TimeoutError('Identify unavailable'))
            raise TimeoutError('applied flash; no response')
        self.flasher.flash = applied_then_lost
        self.assertEqual(engine.run()['status'], 'diagnostic-halt')
        self.flasher.version = original_version
        self.assertFalse(self.journal().is_done('mcu_flash'))
        self.assertIn('mcu_flash.mainboard', self.journal().data['intents'])
        self.assertNotIn('mcu_flash.mainboard.identified', self.journal().data['intents'])
        self.assertEqual(self.flasher.version('mainboard'), migrate.MCU_TARGETS['mainboard'])
        before = self.state_path.read_bytes()
        status, out = self.dispatch('restore')
        self.assertEqual(status, 4, out)
        self.assertIn('reset', out.lower())
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assert_recovery_retained()

    def test_reset_model_can_actually_restore_before_any_flash(self):
        engine = migrate.MigrationEngine(self.host, self.flasher, self.journal(), self._refs_dict())
        self.assertEqual(engine.run(until='mcu_flash')['status'], 'interrupted')
        status, out = self.dispatch('restore')
        self.assertEqual(status, 0, out)
        self.assertTrue(self.journal().is_done('restored'))
        self.assertTrue(self.host.is_symlink('/home/mks'))
        self.assertTrue(self.host.exists('/home/qidi/iso_version.txt'))
        self.assertTrue(self.host.exists(migrate.SANDBOX + '/baseline.json'))

    def test_restore_invalid_snapshot_is_diagnosed_not_success(self):
        self.assertEqual(self.dispatch('run', persistent=True)[0], 0)
        self.host.write_file(migrate.SANDBOX + '/baseline.json', b'{}')
        before = self.state_path.read_bytes()
        status, out = self.dispatch('restore', persistent=True)
        self.assertEqual(status, 4, out)
        self.assertIn('DIAGNOSE ANGEHALTEN', out)
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assert_recovery_retained()

    def test_diagnostic_and_session_journal_errors_are_controlled_for_finalize_and_restore(self):
        self.assertEqual(self.dispatch('run', persistent=True)[0], 0)
        for mode, method in [('finalize', '_finalize_locked'), ('restore', '_restore_modern_locked')]:
            for error in (migrate.DiagnosticHalt('operator diagnosis'), JournalError('session journal invalid')):
                with self.subTest(mode=mode, error=type(error).__name__), \
                        mock.patch.object(migrate.MigrationEngine, method, side_effect=error):
                    status, out = self.dispatch(mode, persistent=True)
                    self.assertEqual(status, 4, out)
                    self.assertIn(str(error), out)
                    self.assertIn('DIAGNOSE ANGEHALTEN', out)
                    self.assert_recovery_retained()

    def test_real_target_session_error_is_controlled_before_target_mutation(self):
        self.assertEqual(self.dispatch('run', persistent=True)[0], 0)
        owner = self.root / '.q2m-control/owner.json'
        owner.write_bytes(b'{invalid-owner')
        before = self.state_path.read_bytes()
        for mode in ('finalize', 'restore'):
            with self.subTest(mode=mode):
                status, out = self.dispatch(mode, persistent=True)
                self.assertEqual(status, 4, out)
                self.assertIn('invalid target owner record', out)
                self.assertEqual(self.state_path.read_bytes(), before)
                self.assertEqual(owner.read_bytes(), b'{invalid-owner')
                self.assert_recovery_retained()

    def test_reset_veto_uses_journal_reloaded_inside_target_lock(self):
        engine = migrate.MigrationEngine(self.host, self.flasher, self.journal(), self._refs_dict())
        self.assertEqual(engine.run(until='mcu_flash')['status'], 'interrupted')
        original_session = Progress.target_session
        @contextlib.contextmanager
        def publish_flash_before_lock(store, *args, **kwargs):
            # Simulate another writer completing after CLI construction but
            # before its real lock+reload. Intent is a veto, not MCU evidence.
            concurrent = Progress(store.path)
            concurrent.intent('mcu_flash.mainboard', {'applied': 'unknown'})
            with original_session(store, *args, **kwargs):
                yield
        before = self.state_path.read_bytes()
        with mock.patch.object(Progress, 'target_session', publish_flash_before_lock):
            status, out = self.dispatch('restore')
        self.assertEqual(status, 4, out)
        self.assertIn('reset', out.lower())
        self.assertEqual(self.state_path.read_bytes(), before)
        self.assert_recovery_retained()

    def test_corrupt_journal_constructor_is_controlled_and_preserves_backup(self):
        self.assertEqual(self.dispatch('run', persistent=True)[0], 0)
        path = self.root / 'q2m-progress.json'
        path.write_bytes(b'{not-json')
        before = self.state_path.read_bytes()
        for mode in ('run', 'finalize', 'restore'):
            with self.subTest(mode=mode):
                status, out = self.dispatch(mode)
                self.assertEqual(status, 4, out)
                self.assertIn('invalid journal', out)
                self.assertIn('DIAGNOSE ANGEHALTEN', out)
                self.assertEqual(path.read_bytes(), b'{not-json')
                self.assertEqual(self.state_path.read_bytes(), before)
                self.assertTrue(self.host.exists(migrate.SANDBOX + '/qidi'))
                self.assertTrue(self.host.exists(migrate.SANDBOX + '/baseline.json'))

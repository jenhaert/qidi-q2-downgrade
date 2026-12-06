"""Phase 5 acceptance/finalization: no hardware, installer or automatic approval."""
import copy
import fcntl
import json
from unittest.mock import patch
from q2m import migrate
from q2m.host import HostConnectionError
from q2m.progress import Progress
from test_migrate_engine import EngineTestBase
from acceptance_fixtures import CHECKS, prepare_lab_acceptance, approve_lab

class AcceptanceTests(EngineTestBase):
    def complete(self):
        self.assertEqual(self.engine.run()['status'], 'complete')

    def api(self):
        self.assertTrue(callable(getattr(self.engine, 'record_acceptance', None)),
                        'missing explicit manual acceptance record API')

    def fresh(self):
        return migrate.MigrationEngine(self.host,
            migrate.SimulatedFlasher(state=copy.deepcopy(self.flasher.state)),
            Progress(self.progress.path), self.engine.refs)

    def refusal(self, engine=None):
        with patch.object(self.host, 'remove', side_effect=AssertionError('premature remove')):
            with self.assertRaises(RuntimeError):
                (engine or self.engine).finalize()
        self.assertTrue(self.host.exists(migrate.SANDBOX))

    def test_completed_run_without_acceptance_never_consumes_sandbox(self):
        self.complete()
        with self.assertRaisesRegex(RuntimeError, 'acceptance'):
            self.engine.finalize()
        self.assertTrue(self.host.exists(migrate.SANDBOX))

    def test_post_superuser_bound_manual_acceptance_and_scoped_finalization(self):
        self.api(); self.complete(); evidence = approve_lab(self, self.engine)
        sentinel = self.root / 'root/keep-me'; sentinel.write_text('untouched')
        before = len(self.host.service_calls)
        # Completed accepted run revalidates the accepted state, never replays stock config.
        self.assertEqual(self.fresh().run()['status'], 'complete')
        self.assertEqual(len(self.host.service_calls), before)
        self.assertEqual(self.fresh().finalize()['status'], 'finalized')
        self.assertFalse(self.host.exists(migrate.SANDBOX))
        self.assertEqual(sentinel.read_text(), 'untouched')
        self.assertEqual(self.fresh().finalize()['status'], 'already-finalized')
        data = Progress(self.progress.path).data
        self.assertEqual(data['acceptance']['evidence'], evidence)
        self.assertEqual(data['intents']['finalization']['binding'], self.progress.binding)

    def test_missing_false_empty_or_nonboolean_check_refused(self):
        self.api(); self.complete(); valid = prepare_lab_acceptance(self, self.engine)
        for name in CHECKS:
            for bad in (None, {'ok': False, 'evidence': 'failed'}, {'ok': True, 'evidence': ''},
                        {'ok': 1, 'evidence': 'not bool'}):
                evidence = copy.deepcopy(valid)
                if bad is None: del evidence['checks'][name]
                else: evidence['checks'][name] = bad
                with self.subTest(check=name, bad=bad), self.assertRaises(RuntimeError):
                    self.engine.record_acceptance(evidence, approve=True)
                self.assertNotIn('acceptance', Progress(self.progress.path).data)
        self.refusal()

    def test_explicit_approval_required_never_finalize_autoaccept(self):
        self.api(); self.complete(); evidence = prepare_lab_acceptance(self, self.engine)
        for approval in (False, None, 1, 'yes'):
            with self.subTest(approval=approval), self.assertRaises(RuntimeError):
                self.engine.record_acceptance(evidence, approve=approval)
        self.refusal()

    def test_unversioned_foreign_target_run_snapshot_and_empty_operator_refused(self):
        self.api(); self.complete(); valid = prepare_lab_acceptance(self, self.engine)
        for field in ('schema', 'binding', 'snapshot', 'state_digest', 'installer_session', 'operator'):
            evidence = copy.deepcopy(valid)
            if field == 'binding': evidence[field]['run_id'] = 'foreign'
            else: evidence[field] = ''
            with self.subTest(field=field), self.assertRaises(RuntimeError):
                self.engine.record_acceptance(evidence, approve=True)
        evidence = copy.deepcopy(valid); evidence['binding']['target']['inode'] += 1
        with self.assertRaises(RuntimeError): self.engine.record_acceptance(evidence, approve=True)
        self.refusal()

    def test_no_session_or_unaudited_session_refused(self):
        self.api(); self.complete()
        with self.assertRaises(RuntimeError): self.engine.acceptance_candidate()
        evidence = prepare_lab_acceptance(self, self.engine)
        self.progress.reload()
        self.progress.data['installer_session']['hashes']['bunnybox_sha256'] = 'f' * 64
        self.progress.save()
        with self.assertRaises(RuntimeError): self.engine.record_acceptance(evidence, approve=True)
        self.refusal()

    def test_stale_candidate_cannot_attest_unseen_drift(self):
        self.api(); self.complete(); evidence = prepare_lab_acceptance(self, self.engine)
        self.host.write_file('/home/mks/printer_data/config/printer.cfg', '# new unapproved cfg')
        with self.assertRaises(RuntimeError): self.engine.record_acceptance(evidence, approve=True)
        self.refusal()

    def test_new_config_drift_after_acceptance_halts_without_stock_replay(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.host.write_file('/home/mks/printer_data/config/printer.cfg', '# unapproved new drift')
        self.refusal(self.fresh())
        self.assertEqual(self.fresh().run()['status'], 'diagnostic-halt')

    def test_deleted_mcu_id_after_acceptance_refused(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.host.remove('/home/mks/printer_data/config/MCU_ID.cfg')
        self.refusal(self.fresh())

    def test_device_reset_after_acceptance_refused(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.flasher.state = migrate.SimulatedFlasher().state
        self.refusal(self.fresh())

    def test_serial_drift_after_acceptance_refused(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.flasher.state['box']['serial_hex'] = 'DIFFERENT_DEVICE'
        self.refusal(self.fresh())

    def test_service_health_drift_after_acceptance_refused(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.host.systemctl('stop', 'klipper')
        self.refusal(self.fresh())

    def test_installer_hash_drift_after_acceptance_refused(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.host.write_file('/home/mks/aio_menu.sh', '# new installer')
        self.refusal(self.fresh())

    def test_empty_aio_snapshot_and_missing_component_refused(self):
        self.api(); self.complete(); evidence = prepare_lab_acceptance(self, self.engine)
        self.host.remove('/home/mks/aio_config_backup/printer.cfg')
        with self.assertRaises(RuntimeError): self.engine.record_acceptance(evidence, approve=True)
        self.host.write_file('/home/mks/aio_config_backup/printer.cfg', 'nonempty')
        self.host.remove('/home/mks/Happy-Hare/mmu.py')
        with self.assertRaises(RuntimeError): self.engine.acceptance_candidate()
        self.refusal()

    def test_empty_baseline_after_acceptance_preserved(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.host.write_file(migrate.SANDBOX + '/baseline.json', '{}')
        self.refusal(self.fresh())

    def test_backup_drift_after_acceptance_preserved(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.host.remove(migrate.SANDBOX + '/qidi/printer_data/gcodes/job.gcode')
        self.refusal(self.fresh())

    def test_applied_delete_ack_loss_fresh_engine_finishes_without_second_remove(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        original = self.host.remove; calls = []
        def applied(path):
            data = Progress(self.progress.path).data
            intent = data['intents']['finalization']
            self.assertEqual(intent['binding'], self.progress.binding)
            self.assertEqual(intent['snapshot'], data['snapshot'])
            self.assertTrue(intent['acceptance_digest'])
            self.assertFalse('finalized' in data['steps'])
            calls.append(path); original(path)
            raise HostConnectionError('actually removed; ACK lost')
        with patch.object(self.host, 'remove', side_effect=applied):
            with self.assertRaises(HostConnectionError): self.engine.finalize()
        self.assertEqual(calls, [migrate.SANDBOX])
        self.assertFalse(self.host.exists(migrate.SANDBOX))
        with patch.object(self.host, 'remove', side_effect=AssertionError('second destructive call')):
            self.assertEqual(self.fresh().finalize()['status'], 'finalized')
            self.assertEqual(self.fresh().finalize()['status'], 'already-finalized')

    def test_missing_sandbox_without_own_intent_cannot_finish(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        self.host.remove(migrate.SANDBOX)
        with self.assertRaises(RuntimeError): self.fresh().finalize()
        self.assertFalse(Progress(self.progress.path).is_done('finalized'))

    def test_forged_done_alone_never_consumes_sandbox(self):
        self.complete(); self.progress.done('finalized')
        self.refusal(self.fresh())

    def test_ack_loss_then_state_drift_cannot_claim_done(self):
        self.api(); self.complete(); approve_lab(self, self.engine)
        original = self.host.remove
        def applied(path): original(path); raise HostConnectionError('ACK lost')
        with patch.object(self.host, 'remove', side_effect=applied):
            with self.assertRaises(HostConnectionError): self.engine.finalize()
        self.host.write_file('/home/mks/printer_data/config/printer.cfg', '# drift after loss')
        with self.assertRaises(RuntimeError): self.fresh().finalize()
        self.assertFalse(Progress(self.progress.path).is_done('finalized'))

    def test_record_and_finalize_hold_same_target_lock(self):
        self.api(); self.complete(); evidence = prepare_lab_acceptance(self, self.engine)
        with (self.root / '.q2m-control/target.lock').open('a+b') as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(RuntimeError, 'lock'):
                self.engine.record_acceptance(evidence, approve=True)
            with self.assertRaisesRegex(RuntimeError, 'lock'): self.engine.finalize()
        self.assertNotIn('acceptance', Progress(self.progress.path).data)

    def test_restore_after_failed_acceptance_keeps_baseline(self):
        self.api(); self.complete(); evidence = prepare_lab_acceptance(self, self.engine)
        evidence['checks']['wizard']['ok'] = False
        with self.assertRaises(RuntimeError): self.engine.record_acceptance(evidence, approve=True)
        self.assertTrue(self.engine.restore_modern())
        self.assertTrue(self.host.exists(migrate.SANDBOX + '/baseline.json'))
        with self.assertRaises(RuntimeError): self.engine.record_acceptance(evidence, approve=True)

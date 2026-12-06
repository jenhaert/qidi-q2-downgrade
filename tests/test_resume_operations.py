"""Phase 3c: durable host operations, applied write then lost reply."""
import copy
import json
from unittest.mock import patch

from q2m import migrate
from q2m.host import HostConnectionError
from q2m.progress import Progress
from test_migrate_engine import EngineTestBase


class ResumeOperationsTests(EngineTestBase):
    def fresh(self):
        # New engine/journal reader and adapter; only device state survives.
        adapter = migrate.SimulatedFlasher(state=copy.deepcopy(self.flasher.state))
        return migrate.MigrationEngine(self.host, adapter,
                                      Progress(self.progress.path), self.engine.refs)

    def before(self, step):
        result = self.engine.run(until=step)
        self.assertEqual(result['status'], 'interrupted', result)

    def through(self, step):
        following = migrate.STEP_ORDER[migrate.STEP_ORDER.index(step) + 1]
        engine = self.fresh()
        result = engine.run(until=following)
        return engine, result

    def assert_halt(self, step):
        engine, result = self.through(step)
        self.assertEqual(result['status'], 'diagnostic-halt', result)
        self.assertFalse(engine.progress.is_done(step))

    def lost_reply(self, primitive, step, arguments):
        self.before(step)
        original = getattr(self.host, primitive)
        calls = []
        durable_intents = []
        def applied(*args):
            if args == arguments:
                calls.append(args)
                durable_intents.append(copy.deepcopy(json.loads(self.progress.path.read_text())['intents']))
            original(*args)
            if args == arguments and len(calls) == 1:
                raise HostConnectionError(primitive + ' applied; ACK lost')
        with patch.object(self.host, primitive, applied):
            first = self.engine.run()
            self.assertEqual(first['status'], 'connection-lost', first)
            self.assertFalse(Progress(self.progress.path).is_done(step))
            engine, resumed = self.through(step)
        self.assertEqual(resumed['status'], 'interrupted', resumed)
        self.assertTrue(engine.progress.is_done(step))
        self.assertEqual(len(calls), 1, 'applied operation must not be repeated')
        self.assertIn(step, durable_intents[0], 'intent must be on disk BEFORE mutation')
        for detail in durable_intents[0].values():
            self.assertEqual(detail['binding'], engine.progress.binding)
            self.assertEqual(detail['snapshot'], engine.progress.data['snapshot'])
        self.assertFalse(self.host.exists(migrate.SANDBOX + '/qidi/qidi'))
        return durable_intents[0]

    def test_backup_move_applied_ack_loss(self):
        intents = self.lost_reply('move', 'backup_structure',
                                  (migrate.MODERN_HOME, migrate.SANDBOX + '/qidi'))
        self.assertIn('backup_structure', intents)
        self.assertFalse(self.host.exists(migrate.MODERN_HOME))
        self.assertIn('01.01.02.04', self.host.read_text(migrate.SANDBOX + '/qidi/iso_version.txt'))

    def test_structure_remove_applied_ack_loss(self):
        intents = self.lost_reply('remove', 'structure_swap', (migrate.LEGACY_HOME,))
        self.assertIn('structure_swap', intents)
        self.assertTrue(self.host.is_dir(migrate.LEGACY_HOME))

    def test_structure_mkdir_applied_ack_loss(self):
        self.lost_reply('mkdir', 'structure_swap', (migrate.LEGACY_HOME,))
        self.assertEqual(self.host.listdir(migrate.LEGACY_HOME), [])

    def test_backup_both_trees_halt_without_nested_move(self):
        self.before('backup_structure')
        self.host.copy_within(migrate.MODERN_HOME, migrate.SANDBOX + '/qidi')
        with patch.object(self.host, 'move', side_effect=AssertionError('unexpected move')):
            self.assert_halt('backup_structure')
        self.assertTrue(self.host.is_dir(migrate.MODERN_HOME))
        self.assertFalse(self.host.exists(migrate.SANDBOX + '/qidi/qidi'))

    def test_backup_missing_both_trees_halts(self):
        self.before('backup_structure')
        self.host.remove(migrate.MODERN_HOME)
        self.assert_halt('backup_structure')

    def test_backup_empty_destination_is_not_valid_backup(self):
        self.before('backup_structure')
        self.host.remove(migrate.MODERN_HOME)
        self.host.mkdir(migrate.SANDBOX + '/qidi')
        self.assert_halt('backup_structure')

    def test_backup_changed_source_bytes_halts_before_move(self):
        self.before('backup_structure')
        self.host.write_file(migrate.MODERN_HOME + '/printer_data/gcodes/job.gcode', 'alien')
        with patch.object(self.host, 'move', side_effect=AssertionError('unexpected move')):
            self.assert_halt('backup_structure')

    def test_backup_changed_destination_bytes_halts(self):
        self.before('backup_structure')
        self.host.move(migrate.MODERN_HOME, migrate.SANDBOX + '/qidi')
        self.host.write_file(migrate.SANDBOX + '/qidi/iso_version.txt', 'alien')
        self.assert_halt('backup_structure')

    def test_backup_unexpected_extra_node_halts(self):
        self.before('backup_structure')
        self.host.move(migrate.MODERN_HOME, migrate.SANDBOX + '/qidi')
        self.host.write_file(migrate.SANDBOX + '/qidi/alien', 'alien')
        self.assert_halt('backup_structure')

    def test_foreign_real_directory_remains_untouched(self):
        self.before('structure_swap')
        self.host.remove(migrate.LEGACY_HOME)
        self.host.mkdir(migrate.LEGACY_HOME)
        with patch.object(self.host, 'remove', side_effect=AssertionError('foreign delete')):
            self.assert_halt('structure_swap')
        self.assertTrue(self.host.is_dir(migrate.LEGACY_HOME))

    def test_unexpected_source_symlink_remains_untouched(self):
        self.before('structure_swap')
        self.host.remove(migrate.LEGACY_HOME)
        self.host.symlink('/home/alien', migrate.LEGACY_HOME)
        self.assert_halt('structure_swap')
        self.assertTrue(self.host.is_symlink(migrate.LEGACY_HOME))

    def test_absent_source_without_remove_intent_halts(self):
        self.before('structure_swap')
        self.host.remove(migrate.LEGACY_HOME)
        self.assert_halt('structure_swap')
        self.assertFalse(self.host.exists(migrate.LEGACY_HOME))

    def test_own_mkdir_with_foreign_contents_halts_without_delete(self):
        self.before('structure_swap')
        original = self.host.mkdir
        def applied(path):
            original(path)
            if path == migrate.LEGACY_HOME:
                raise HostConnectionError('mkdir applied; ACK lost')
        with patch.object(self.host, 'mkdir', applied):
            self.assertEqual(self.engine.run()['status'], 'connection-lost')
        self.host.write_file(migrate.LEGACY_HOME + '/foreign', 'do not delete')
        self.assert_halt('structure_swap')
        self.assertEqual(self.host.read_text(migrate.LEGACY_HOME + '/foreign'), 'do not delete')

    def test_backup_ignores_volatile_atime_mtime(self):
        import os
        self.before('backup_structure')
        for path in (migrate.MODERN_HOME, migrate.MODERN_HOME + '/iso_version.txt'):
            os.utime(self.host.abs(path), ns=(1, 2))
        engine, result = self.through('backup_structure')
        self.assertEqual(result['status'], 'interrupted', result)
        self.assertTrue(engine.progress.is_done('backup_structure'))

    def test_backup_valid_tree_without_own_move_intent_halts(self):
        self.before('backup_structure')
        self.host.move(migrate.MODERN_HOME, migrate.SANDBOX + '/qidi')
        self.assert_halt('backup_structure')

    def test_backup_directory_alias_is_not_a_valid_tree(self):
        self.before('backup_structure')
        self.host.move(migrate.MODERN_HOME, '/home/foreign')
        self.host.symlink('/home/foreign', migrate.SANDBOX + '/qidi')
        self.assert_halt('backup_structure')

    def test_foreign_empty_directory_after_remove_intent_halts(self):
        self.before('structure_swap')
        original = self.host.remove
        def applied(path):
            original(path)
            if path == migrate.LEGACY_HOME:
                raise HostConnectionError('remove applied; ACK lost')
        with patch.object(self.host, 'remove', applied):
            self.assertEqual(self.engine.run()['status'], 'connection-lost')
        self.host.mkdir(migrate.LEGACY_HOME)
        self.assert_halt('structure_swap')
        self.assertTrue(self.host.is_dir(migrate.LEGACY_HOME))

    def test_foreign_run_or_snapshot_operation_intent_halts(self):
        self.before('structure_swap')
        original = self.host.mkdir
        def applied(path):
            original(path)
            if path == migrate.LEGACY_HOME:
                raise HostConnectionError('mkdir applied; ACK lost')
        with patch.object(self.host, 'mkdir', applied):
            self.assertEqual(self.engine.run()['status'], 'connection-lost')
        original_journal = json.loads(self.progress.path.read_text())
        for field in ('binding', 'snapshot'):
            with self.subTest(field=field):
                journal = copy.deepcopy(original_journal)
                journal['intents']['structure_swap.mkdir'][field] = 'foreign'
                self.progress.path.write_text(json.dumps(journal))
                self.assert_halt('structure_swap')
                self.assertTrue(self.host.is_dir(migrate.LEGACY_HOME))

    def test_structure_validates_backup_before_removal(self):
        self.before('structure_swap')
        self.host.write_file(migrate.SANDBOX + '/qidi/printer_data/gcodes/job.gcode', 'alien')
        self.assert_halt('structure_swap')
        self.assertTrue(self.host.is_symlink(migrate.LEGACY_HOME))

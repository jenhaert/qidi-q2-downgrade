"""Phase 3: durable target/run journals and actual post-write failures."""
import json
import multiprocessing
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from q2m import migrate
from q2m.host import HostConnectionError, LocalHost
from q2m.progress import Progress
from test_migrate_engine import EngineTestBase


def held_run(root, journal, refs, entered, release, queue):
    host = LocalHost(root)
    engine = migrate.MigrationEngine(host, migrate.SimulatedFlasher(), Progress(journal), refs)
    def hold():
        entered.set()
        if not release.wait(15):
            raise RuntimeError('parent did not release')
    engine._step_preflight = hold
    queue.put(engine.run(until='stage_services'))


class JournalContracts(EngineTestBase):
    def fresh(self, path=None, host=None, flasher=None):
        return migrate.MigrationEngine(host or self.host, flasher or self.flasher,
                                      Progress(path or self.tmp / 'progress.json'), self._refs_dict())

    def test_journal_is_bound_to_canonical_target_and_run(self):
        self.engine.run(until='stage_services')
        data = json.loads(self.progress.path.read_text())
        self.assertEqual(data.get('schema'), 2)
        self.assertEqual(data['target']['root'], str(self.root.resolve()))
        import uuid
        self.assertEqual(str(uuid.UUID(data['run_id'])), data['run_id'])
        other = self.tmp / 'other-root'
        other.mkdir()
        result = self.fresh(host=LocalHost(str(other))).run()
        self.assertEqual(result['status'], 'diagnostic-halt')
        self.assertIn('target', result['reason'])
        self.assertEqual(list(other.iterdir()), [])

    def test_unbound_done_journal_and_truncation_are_diagnostic_without_host_write(self):
        for raw in ('{"steps":{"preflight":{}},"notes":[]}', '{"schema":2,'):
            with self.subTest(raw=raw):
                self.progress.path.write_text(raw)
                before = list(self.host.service_calls)
                try:
                    result = self.fresh().run()
                except RuntimeError as exc:
                    self.assertRegex(str(exc), 'journal|Journal')
                else:
                    self.assertEqual(result['status'], 'diagnostic-halt')
                self.assertEqual(self.host.service_calls, before)
                self.assertFalse((self.root / '.q2m-control').exists())

    def test_atomic_save_preserves_previous_reader_on_replace_failure(self):
        self.engine.run(until='stage_services')
        previous = self.progress.path.read_bytes()
        with patch('os.replace', side_effect=OSError('power fail before rename')):
            with self.assertRaises(OSError):
                self.progress.note('must not truncate committed journal')
        self.assertEqual(self.progress.path.read_bytes(), previous)
        self.assertFalse(any(self.progress.path.parent.glob('.progress.json.*.tmp')))

    def test_atomic_save_fsyncs_file_then_rename_then_parent(self):
        self.engine.run(until='stage_services')
        events = []
        real_fsync, real_replace = os.fsync, os.replace
        def sync(fd):
            events.append('sync-dir' if os.path.isdir('/proc/self/fd/' + str(fd)) else 'sync-file')
            return real_fsync(fd)
        def replace(src, dst):
            events.append('replace')
            return real_replace(src, dst)
        with patch('os.fsync', side_effect=sync), patch('os.replace', side_effect=replace):
            self.progress.note('durable')
        self.assertEqual(events, ['sync-file', 'replace', 'sync-dir'])

    def test_two_processes_different_journals_lock_entire_run_restore_finalize(self):
        ctx = multiprocessing.get_context('fork')
        entered, release, queue = ctx.Event(), ctx.Event(), ctx.Queue()
        proc = ctx.Process(target=held_run, args=(str(self.root), str(self.progress.path),
                           self._refs_dict(), entered, release, queue))
        proc.start()
        try:
            self.assertTrue(entered.wait(10))
            for operation in ('run', 'restore_modern', 'finalize'):
                with self.subTest(operation=operation):
                    engine = self.fresh(path=self.tmp / 'competitor.json')
                    try:
                        result = getattr(engine, operation)()
                    except RuntimeError as exc:
                        self.assertIn('lock', str(exc).lower())
                    else:
                        self.assertEqual(result['status'], 'diagnostic-halt')
                        self.assertIn('lock', result['reason'].lower())
            self.assertFalse((self.tmp / 'competitor.json').exists())
        finally:
            release.set()
            proc.join(20)
            if proc.is_alive():
                proc.terminate(); proc.join()
        self.assertEqual(proc.exitcode, 0)
        self.assertEqual(queue.get(timeout=2)['status'], 'interrupted')
        # Reader existed before child saved. Lock acquisition must reload it.
        result = self.engine.run(until='stage_services')
        self.assertEqual(result['status'], 'interrupted')
        self.assertTrue(self.progress.is_done('preflight'))
        queue.close(); queue.join_thread()

    def test_exception_releases_target_lock(self):
        with patch.object(self.engine, '_step_preflight', side_effect=RuntimeError('unexpected')):
            with self.assertRaisesRegex(RuntimeError, 'unexpected'):
                self.engine.run()
        self.assertEqual(self.fresh().run(until='stage_services')['status'], 'interrupted')

    def test_journal_in_snapshot_scope_is_rejected_before_backup(self):
        engine = self.fresh(path=self.root / 'home/qidi/progress.json')
        result = engine.run()
        self.assertEqual(result['status'], 'diagnostic-halt')
        self.assertIn('journal', result['reason'].lower())
        self.assertEqual(self.host.service_calls, [])
        self.assertFalse(self.host.exists(migrate.SANDBOX))

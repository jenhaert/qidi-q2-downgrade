"""Phase 3b lab-only resume: applied writes with genuinely lost replies."""
import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch

from q2m import migrate
from q2m.host import HostConnectionError
from q2m.progress import Progress
from q2m.restore_snapshot import Snapshot
from test_migrate_engine import EngineTestBase


class ResumeSafetyTests(EngineTestBase):
    def fresh(self, flasher=None):
        return migrate.MigrationEngine(self.host, flasher or self.flasher,
                                      Progress(self.progress.path), self.engine.refs)

    def baseline(self):
        return Path(self.host.abs(migrate.SANDBOX))

    def test_snapshot_is_bound_to_run_target_and_journal_digest(self):
        self.assertEqual(self.engine.run(until='backup_structure')['status'], 'interrupted')
        raw = (self.baseline() / 'baseline.json').read_bytes()
        data = json.loads(raw)
        self.assertEqual(data.get('binding'), self.progress.binding)
        self.assertEqual(self.progress.data.get('snapshot'), hashlib.sha256(raw).hexdigest())

    def test_recomputed_snapshot_checksum_cannot_change_committed_baseline(self):
        self.engine.run(until='backup_structure')
        data = json.loads((self.baseline() / 'baseline.json').read_bytes())
        data['mcus']['toolhead'] = 'alien'
        raw = json.dumps(data).encode()
        (self.baseline() / 'baseline.json').write_bytes(raw)
        (self.baseline() / 'complete').write_text(hashlib.sha256(raw).hexdigest())
        calls = list(self.host.service_calls)
        result = self.fresh().run()
        self.assertEqual(result['status'], 'diagnostic-halt', result)
        self.assertTrue(self.host.is_dir(migrate.MODERN_HOME))
        self.assertEqual(calls, self.host.service_calls)

    def test_snapshot_from_old_run_cannot_be_adopted_by_new_journal(self):
        self.engine.run(until='backup_structure')
        self.progress.path.unlink()
        (self.root / '.q2m-control/owner.json').unlink()
        before = list(self.host.service_calls)
        result = self.fresh().run()
        self.assertEqual(result['status'], 'diagnostic-halt', result)
        self.assertEqual(self.host.service_calls, before)
        self.assertTrue(self.host.is_dir(migrate.MODERN_HOME))

    def test_missing_journal_digest_cannot_adopt_existing_snapshot(self):
        self.engine.run(until='backup_structure')
        data = json.loads(self.progress.path.read_text())
        data['snapshot'] = None
        self.progress.path.write_text(json.dumps(data))
        result = self.fresh().run()
        self.assertEqual(result['status'], 'diagnostic-halt', result)
        self.assertTrue(self.host.is_dir(migrate.MODERN_HOME))

    def test_complete_publish_ack_loss_recovers_but_partial_publish_does_not(self):
        original = Snapshot._publish
        def lost(snapshot, name, raw):
            original(snapshot, name, raw)
            if name == 'complete':
                raise HostConnectionError('complete marker durable; ACK lost')
        with patch.object(Snapshot, '_publish', lost):
            self.assertEqual(self.engine.run()['status'], 'connection-lost')
        result = self.fresh().run()
        self.assertEqual(result['status'], 'complete', result)
        self.setUp()
        def partial(snapshot, name, raw):
            original(snapshot, name, raw)
            if name == 'baseline.json':
                raise HostConnectionError('baseline durable, marker never published')
        with patch.object(Snapshot, '_publish', partial):
            self.assertEqual(self.engine.run()['status'], 'connection-lost')
        before = list(self.host.service_calls)
        result = self.fresh().run()
        self.assertEqual(result['status'], 'diagnostic-halt', result)
        self.assertEqual(before, self.host.service_calls)
        self.assertTrue(self.host.is_dir(migrate.MODERN_HOME))

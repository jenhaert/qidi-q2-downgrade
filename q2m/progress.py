"""Atomic journals and process-exclusive target sessions for the gated lab."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import tempfile
import time
import uuid

DEFAULT_STATE = Path(__file__).resolve().parent.parent / "state" / "progress.json"


class JournalError(RuntimeError):
    """Invalid, foreign, or concurrently owned migration journal."""


def atomic_json(path, data):
    """Publish a whole document; a failed publish never truncates the old one."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix='.' + path.name + '.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w') as handle:
            json.dump(data, handle, indent=2, ensure_ascii=False)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
        parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


class Progress:
    def __init__(self, path=DEFAULT_STATE):
        self.path = Path(path).resolve()
        self._locked = False
        self.reload()

    def reload(self):
        try:
            self.data = json.loads(self.path.read_text()) if self.path.exists() else {"steps": {}, "notes": []}
            if not isinstance(self.data, dict) or not isinstance(self.data.get('steps'), dict) or not isinstance(self.data.get('notes'), list):
                raise ValueError('steps/notes have invalid types')
            if self.data.get('schema') == 2:
                if str(uuid.UUID(self.data['run_id'])) != self.data['run_id']:
                    raise ValueError('invalid run UUID')
                if not isinstance(self.data['target'], dict) or not isinstance(self.data['intents'], dict):
                    raise ValueError('invalid binding/intent')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise JournalError('invalid journal: ' + str(exc)) from exc

    @staticmethod
    def target_identity(root):
        root = Path(root).resolve()
        info = root.stat()
        return {'root': str(root), 'device': info.st_dev, 'inode': info.st_ino}

    def _check_binding(self, target):
        if self.data.get('schema') == 2:
            if self.data['target'] != target:
                raise JournalError('journal target identity mismatch')
        elif self.data.get('schema') is not None or self.data['steps'] or self.data.get('intents'):
            raise JournalError('unbound or unsupported journal history; diagnosis required')

    @contextmanager
    def target_session(self, root, forbidden=()):
        """Lock the target for the ENTIRE operation, then discard stale reads.

        Lock inode is never removed. Its location is outside recovery scope;
        journals in a snapshotted/restored subtree are explicitly rejected.
        An owner record also prevents a second journal adopting an old run.
        """
        target = self.target_identity(root)
        for path in forbidden:
            scoped = Path(root) / path.lstrip('/')
            if self.path.is_relative_to(scoped.resolve()):
                raise JournalError('journal path overlaps snapshot/recovery scope: ' + str(self.path))
        self.reload()
        self._check_binding(target)
        control = Path(target['root']) / '.q2m-control'
        control.mkdir(exist_ok=True)
        handle = (control / 'target.lock').open('a+b')
        try:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise JournalError('target lock busy; another run/restore/finalize is active') from exc
            self.reload()
            self._check_binding(target)
            if self.data.get('schema') != 2:
                self.data.update(schema=2, target=target, run_id=str(uuid.uuid4()), intents={}, snapshot=None)
            owner = {'target': target, 'run_id': self.data['run_id'], 'journal': str(self.path)}
            owner_path = control / 'owner.json'
            if owner_path.exists():
                try:
                    actual = json.loads(owner_path.read_text())
                except (OSError, ValueError) as exc:
                    raise JournalError('invalid target owner record') from exc
                if actual != owner:
                    raise JournalError('target owned by another journal/run; diagnosis required')
            else:
                # Journal first: if owner publish is interrupted, the same
                # bound journal can recover without inventing a new run UUID.
                self.save()
                atomic_json(owner_path, owner)
            self._locked = True
            yield
        finally:
            self._locked = False
            handle.close()  # close releases flock, including every exception

    @property
    def binding(self):
        return {'target': self.data['target'], 'run_id': self.data['run_id']}

    def is_done(self, step: str) -> bool:
        return step in self.data['steps']

    def done(self, step: str, detail=None) -> bool:
        if self.is_done(step):
            return False
        self.data['steps'][step] = {'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'detail': detail}
        self.save()
        return True

    def intent(self, step, detail=None):
        if step not in self.data['intents']:
            self.data['intents'][step] = detail if detail is not None else {}
            self.save()
        return self.data['intents'][step]

    def note(self, message: str) -> None:
        self.data['notes'].append({'at': time.strftime('%Y-%m-%d %H:%M:%S'), 'message': message})
        self.save()

    def save(self) -> None:
        atomic_json(self.path, self.data)

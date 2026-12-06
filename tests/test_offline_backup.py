"""Exercise the local-only AP2 verification and throwaway restore boundary."""

import contextlib
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest

from q2m import offline_backup


class OfflineBackupTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.bundle = self.root / 'bundle'
        self.bundle.mkdir()
        self.scratch = self.root / 'scratch'
        self.scratch.mkdir()

    def write_bundle(self, kind, acquisition, payloads):
        entries = []
        for role, data in payloads.items():
            name = role + '.bin'
            (self.bundle / name).write_bytes(data)
            entries.append(dict(role=role, file=name, bytes=len(data),
                                sha256=hashlib.sha256(data).hexdigest()))
        return dict(version=1, kind=kind, acquisition=acquisition, artifacts=entries)

    def verify(self, manifest, *flags, pin=True):
        data = json.dumps(manifest).encode('utf-8')
        (self.bundle / 'backup.json').write_bytes(data)
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = offline_backup.main([
                str(self.bundle), '--manifest-sha256',
                hashlib.sha256(data).hexdigest() if pin else '0' * 64, *flags,
            ])
        return code, json.loads(output.getvalue())

    def raw(self):
        return self.write_bundle('emmc', 'offline', {
            'user-area': b'\x11' * 4096, 'boot0': b'\x22' * 512,
            'boot1': b'\x33' * 512, 'partition-table': b'LAB partition map',
        })

    geometry = ('--user-area-bytes', '4096', '--boot0-bytes', '512', '--boot1-bytes', '512')

    def test_raw_bundle_and_throwaway_copy_never_imply_device_restore(self):
        manifest = self.raw()
        before = {p.name: p.read_bytes() for p in self.bundle.iterdir()}
        code, result = self.verify(manifest, *self.geometry, '--probe-dir', str(self.scratch))
        self.assertEqual(code, 0, result)
        self.assertEqual(result['status'], 'verified-offline-artifacts')
        self.assertEqual(result['restore_probe'], 'byte-copy-readback')
        self.assertFalse(result['device_restore_verified'])
        self.assertEqual(list(self.scratch.iterdir()), [])
        self.assertEqual({name: (self.bundle / name).read_bytes() for name in before}, before)

    def test_rehashed_truncation_cannot_pass_independent_geometry(self):
        manifest = self.raw()
        short = b'\x11' * 2048
        (self.bundle / 'user-area.bin').write_bytes(short)
        manifest['artifacts'][0].update(bytes=len(short), sha256=hashlib.sha256(short).hexdigest())
        code, result = self.verify(manifest, *self.geometry)
        self.assertEqual(code, 4)
        self.assertIn('geometry', result['error'])

    def test_raw_bundle_without_boot1_or_external_geometry_is_rejected(self):
        manifest = self.raw()
        self.assertEqual(self.verify(manifest)[0], 4)
        manifest['artifacts'].pop(2)
        self.assertEqual(self.verify(manifest, *self.geometry)[0], 4)

    def test_live_archive_is_not_a_system_image(self):
        manifest = self.write_bundle('file-backup', 'live', {'file-archive': b'opaque archive'})
        code, result = self.verify(manifest)
        self.assertEqual(code, 0, result)
        self.assertEqual(result['status'], 'verified-live-file-artifacts-only')
        self.assertFalse(result['device_restore_verified'])
        manifest['kind'] = 'vendor-image'
        self.assertEqual(self.verify(manifest)[0], 4)

    def test_invalid_pin_and_changed_or_missing_payload_are_rejected(self):
        manifest = self.raw()
        self.assertEqual(self.verify(manifest, *self.geometry, pin=False)[0], 4)
        boot = self.bundle / 'boot0.bin'
        boot.write_bytes(b'\x00' * 512)
        self.assertIn('SHA-256', self.verify(manifest, *self.geometry)[1]['error'])
        boot.unlink()
        self.assertEqual(self.verify(manifest, *self.geometry)[0], 4)

    def test_symlink_fifo_path_traversal_and_duplicate_roles_are_rejected(self):
        manifest = self.raw()
        boot = self.bundle / 'boot0.bin'
        boot.rename(self.root / 'outside')
        boot.symlink_to(self.root / 'outside')
        self.assertEqual(self.verify(manifest, *self.geometry)[0], 4)
        boot.unlink()
        import os
        os.mkfifo(boot)
        self.assertEqual(self.verify(manifest, *self.geometry)[0], 4)
        manifest['artifacts'][1]['file'] = '../outside'
        self.assertEqual(self.verify(manifest, *self.geometry)[0], 4)
        manifest['artifacts'][1]['role'] = 'user-area'
        self.assertEqual(self.verify(manifest, *self.geometry)[0], 4)

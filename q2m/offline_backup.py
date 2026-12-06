"""Verify local backup artifacts; never open a block device or restore a printer."""

from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import stat
import tempfile
from typing import BinaryIO, Iterator

MANIFEST = 'backup.json'
MANIFEST_LIMIT = 64 * 1024
CHUNK = 1 << 20
RAW_REGIONS = ('user-area', 'boot0', 'boot1')
SHA256 = re.compile(r'[0-9a-f]{64}')
FILENAME = re.compile(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}')


class VerificationError(ValueError):
    """The bundle does not satisfy the offline verification contract."""


@contextmanager
def _regular_file(directory: int, name: str) -> Iterator[BinaryIO]:
    # O_PATH latches the inode without opening it for I/O (even for devices/FIFOs).
    fd = os.open(name, os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=directory)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise VerificationError(f'{name}: not a regular file')
        with open(f'/proc/self/fd/{fd}', 'rb') as handle:
            yield handle
    finally:
        os.close(fd)


def _unique_keys(pairs: list[tuple]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise VerificationError(f'duplicate manifest key: {key!r}')
        result[key] = value
    return result


def _digest(value: object) -> bool:
    return isinstance(value, str) and SHA256.fullmatch(value) is not None


def _read_manifest(directory: int, manifest_sha256: str) -> dict:
    if not _digest(manifest_sha256):
        raise VerificationError('expected manifest SHA-256 must be 64 lowercase hex characters')
    with _regular_file(directory, MANIFEST) as source:
        data = source.read(MANIFEST_LIMIT + 1)
    if len(data) > MANIFEST_LIMIT:
        raise VerificationError('manifest exceeds size limit')
    if not hmac.compare_digest(hashlib.sha256(data).hexdigest(), manifest_sha256):
        raise VerificationError('manifest SHA-256 mismatch')
    manifest = json.loads(data.decode('utf-8'), object_pairs_hook=_unique_keys)
    if (not isinstance(manifest, dict)
            or set(manifest) != {'version', 'kind', 'acquisition', 'artifacts'}
            or type(manifest['version']) is not int or manifest['version'] != 1):
        raise VerificationError('invalid version 1 backup manifest')
    return manifest


def _artifact_specs(manifest: dict, geometry: dict[str, int | None]) -> tuple[str, list]:
    if manifest['kind'] == 'emmc' and manifest['acquisition'] == 'offline':
        if any(size is None or size <= 0 for size in geometry.values()):
            raise VerificationError('independent source geometry is required for all eMMC regions')
        roles = {*RAW_REGIONS, 'partition-table'}
        status = 'verified-offline-artifacts'
    elif manifest['kind'] == 'file-backup' and manifest['acquisition'] == 'live':
        if any(size is not None for size in geometry.values()):
            raise VerificationError('eMMC geometry is not applicable to a live file backup')
        roles = {'file-archive'}
        status = 'verified-live-file-artifacts-only'
    else:
        raise VerificationError('unsupported backup kind/acquisition; vendor images are separate')

    entries = manifest['artifacts']
    if not isinstance(entries, list) or len(entries) != len(roles):
        raise VerificationError('wrong number of artifacts for this backup kind')
    filenames = {MANIFEST}
    for entry in entries:
        if not isinstance(entry, dict) or set(entry) != {'role', 'file', 'bytes', 'sha256'}:
            raise VerificationError('invalid artifact record')
        role, name, size = entry['role'], entry['file'], entry['bytes']
        if not isinstance(role, str) or role not in roles:
            raise VerificationError('unexpected or duplicate artifact role')
        if not isinstance(name, str) or not FILENAME.fullmatch(name) or name in filenames:
            raise VerificationError('unsafe or duplicate artifact filename')
        if type(size) is not int or size <= 0 or not _digest(entry['sha256']):
            raise VerificationError(f'{role}: invalid size or SHA-256')
        if role in geometry and size != geometry[role]:
            raise VerificationError(f'{role}: manifest size does not match independent source geometry')
        roles.remove(role)
        filenames.add(name)
    return status, entries


def _check_stream(source: BinaryIO, entry: dict, copy: BinaryIO | None = None) -> None:
    role, size = entry['role'], entry['bytes']
    start = os.fstat(source.fileno())
    if start.st_size != size:
        raise VerificationError(f'{role}: size mismatch (expected {size}, got {start.st_size})')
    digest = hashlib.sha256()
    remaining = size
    while remaining:
        chunk = source.read(min(remaining, CHUNK))
        if not chunk:
            raise VerificationError(f'{role}: truncated during verification')
        digest.update(chunk)
        if copy is not None:
            copy.write(chunk)
        remaining -= len(chunk)
    end = os.fstat(source.fileno())
    if source.read(1) or (start.st_size, start.st_mtime_ns, start.st_ctime_ns) != (
            end.st_size, end.st_mtime_ns, end.st_ctime_ns):
        raise VerificationError(f'{role}: changed during verification')
    if not hmac.compare_digest(digest.hexdigest(), entry['sha256']):
        raise VerificationError(f'{role}: SHA-256 mismatch')


def _verify(args: argparse.Namespace) -> dict:
    directory = os.open(args.bundle, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        try:
            manifest = _read_manifest(directory, args.manifest_sha256)
        except RecursionError as exc:
            raise VerificationError('manifest nesting is too deep') from exc
        geometry = {role: getattr(args, role.replace('-', '_') + '_bytes') for role in RAW_REGIONS}
        status, entries = _artifact_specs(manifest, geometry)
        if args.probe_dir is not None:
            # Keep all writes outside the source bundle, including beneath it.
            bundle = Path(f'/proc/self/fd/{directory}').resolve(strict=True)
            probe_dir = args.probe_dir.resolve(strict=True)
            if probe_dir.is_relative_to(bundle):
                raise VerificationError('probe directory must be outside the backup bundle')
        for entry in entries:
            with _regular_file(directory, entry['file']) as source:
                if args.probe_dir is None:
                    _check_stream(source, entry)
                else:
                    with tempfile.TemporaryFile(dir=probe_dir) as copy:
                        _check_stream(source, entry, copy)
                        copy.flush()
                        os.fsync(copy.fileno())
                        copy.seek(0)
                        _check_stream(copy, entry)
    finally:
        os.close(directory)
    return {'status': status, 'kind': manifest['kind'], 'acquisition': manifest['acquisition'],
            'manifest_sha256': args.manifest_sha256, 'artifacts': entries,
            'restore_probe': 'byte-copy-readback' if args.probe_dir is not None else 'not-run',
            'device_restore_verified': False}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('bundle', type=Path, help='local directory containing backup.json')
    parser.add_argument('--manifest-sha256', required=True, help='manifest hash recorded separately')
    for role in RAW_REGIONS:
        parser.add_argument(f'--{role}-bytes', type=int, help=f'independently recorded {role} size')
    parser.add_argument('--probe-dir', type=Path, help='directory outside bundle for throwaway copies')
    args = parser.parse_args(argv)
    try:
        result = _verify(args)
    except (OSError, ValueError, RuntimeError) as exc:
        print(json.dumps({'status': 'rejected', 'error': str(exc), 'device_restore_verified': False}))
        return 4
    print(json.dumps(result, indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

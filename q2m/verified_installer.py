"""Hash-to-exec artifacts. Linux seals are mandatory; no mutable fallback.

This is not a Python sandbox. Registry changes require review, never a caller
supplied hash. Production installer execution remains closed in superuser.
"""
from __future__ import annotations

from contextlib import AbstractContextManager
import fcntl
import hashlib
import os
import platform
import re
import subprocess
import sys
import threading
from types import MappingProxyType
from typing import Mapping

# Independent immutable trust anchor: do not inherit mutable caller metadata.
_AUDITED_BUNNYBOX = MappingProxyType({
    'b8774e8955521bd2efbd93140c174c9b7e9c3fc077b241b3eedf522b9c666d07':
        'Camden-Winder/Bunny-Box ceb4444, locally reviewed 2026-12-06',
})


def clean_environment() -> dict[str, str]:
    """No inherited BASH_ENV/ENV, options, functions, search path or startup files."""
    return {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent',
            'LANG': 'C', 'LC_ALL': 'C', 'TERM': 'dumb'}


def _seal_constant(name: str) -> int:
    # Checked against local Linux UAPI headers linux/fcntl.h and
    # asm-generic/fcntl.h: BASE=1024, ADD=BASE+9, GET=BASE+10.
    # Some Python builds omit these names despite supporting real memfd seals.
    # This is an ABI constant fallback, NEVER a kernel-capability fallback:
    # actual fcntl calls and readback below must succeed, otherwise fail closed.
    if sys.platform != 'linux':
        raise RuntimeError('Linux memfd seals required')
    value = getattr(fcntl, name, None)
    if value is not None:
        return value
    if platform.machine() not in ('x86_64', 'aarch64'):
        raise RuntimeError('unqualified Linux seal ABI')
    return {'F_ADD_SEALS': 1033, 'F_GET_SEALS': 1034,
            'F_SEAL_SEAL': 0x0001, 'F_SEAL_SHRINK': 0x0002,
            'F_SEAL_GROW': 0x0004, 'F_SEAL_WRITE': 0x0008}[name]


def _required_seals() -> int:
    return (_seal_constant('F_SEAL_WRITE') | _seal_constant('F_SEAL_GROW') |
            _seal_constant('F_SEAL_SHRINK') | _seal_constant('F_SEAL_SEAL'))


def _digest_fd(fd: int, size: int) -> str:
    digest = hashlib.sha256()
    offset = 0
    while offset < size:
        block = os.pread(fd, min(65536, size - offset), offset)
        if not block:
            raise RuntimeError('short artifact read')
        digest.update(block)
        offset += len(block)
    return digest.hexdigest()


class SealedArtifact(AbstractContextManager):
    """Own one sealed FD, verify that same FD before building an execution spec.

    Use factories, not direct construction. The argv names only an inherited
    /proc/self/fd descriptor, never the source file. FD identity, seals, size
    and bytes are rechecked on every execution-spec request.
    """
    _lock: threading.RLock
    _fd: int
    _size: int
    _sha256: str
    _identity: tuple[int, int]

    def __init__(self, *args, **kwargs):
        raise TypeError('use verified artifact factories')

    @classmethod
    def _create(cls, data: bytes) -> SealedArtifact:
        required = _required_seals()
        fd = -1
        try:
            fd = os.memfd_create('q2m-verified-installer', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
            offset = 0
            while offset < len(data):
                written = os.write(fd, data[offset:])
                if written <= 0:
                    raise RuntimeError('short artifact write')
                offset += written
            fcntl.fcntl(fd, _seal_constant('F_ADD_SEALS'), required)
            self = object.__new__(cls)
            self._lock = threading.RLock()
            self._fd = fd
            self._size = len(data)
            self._sha256 = hashlib.sha256(data).hexdigest()
            stat = os.fstat(fd)
            self._identity = (stat.st_dev, stat.st_ino)
            self.verify()
            return self
        except BaseException:
            if fd >= 0:
                os.close(fd)
            raise

    @property
    def sha256(self) -> str:
        return self._sha256

    def fileno(self) -> int:
        self.verify()
        return self._fd

    def verify(self) -> None:
        with self._lock:
            if self._fd < 0:
                raise RuntimeError('artifact closed')
            try:
                stat = os.fstat(self._fd)
                required = _required_seals()
                if ((stat.st_dev, stat.st_ino) != self._identity or
                        stat.st_size != self._size or
                        fcntl.fcntl(self._fd, _seal_constant('F_GET_SEALS')) & required != required or
                        _digest_fd(self._fd, self._size) != self._sha256):
                    raise RuntimeError('artifact FD identity/seals/hash mismatch')
            except OSError as error:
                raise RuntimeError('artifact FD invalid') from error

    def execution_spec(self) -> tuple[tuple[str, ...], tuple[int, ...]]:
        with self._lock:
            self.verify()
            return (('/bin/bash', '--noprofile', '--norc', f'/proc/self/fd/{self._fd}'),
                    (self._fd,))

    def close(self) -> None:
        with self._lock:
            if self._fd >= 0:
                fd, self._fd = self._fd, -1
                # A caller externally closing/reusing the number must not make
                # cleanup close an unrelated descriptor. This is not a sandbox
                # against arbitrary in-process Python or concurrent raw os.close.
                try:
                    stat = os.fstat(fd)
                except OSError:
                    return
                if (stat.st_dev, stat.st_ino) == self._identity:
                    os.close(fd)

    def __enter__(self) -> SealedArtifact:
        self.verify()
        return self

    def __exit__(self, *args) -> None:
        self.close()


def prepare_bunnybox(data: bytes) -> SealedArtifact:
    """Accept only exact immutable bytes in the fixed reviewed registry."""
    if type(data) is not bytes:
        raise TypeError('installer must be immutable bytes')
    digest = hashlib.sha256(data).hexdigest()
    if digest not in _AUDITED_BUNNYBOX:
        raise RuntimeError(f'unaudited BunnyBox sha256: {digest}')
    artifact = SealedArtifact._create(data)
    if artifact.sha256 != digest:
        artifact.close()
        raise RuntimeError('sealed artifact digest mismatch')
    return artifact


# Pinned original, not a caller-supplied digest. Derived AIO is local-only;
# other AIO downloads remain outside this BunnyBox hash-to-exec guarantee.
_PINNED_AIO_SHA256 = 'edef7297430c09b54cf73ef6fae365a27c3653cd7cbf95627340af847a53bceb'
_ORIGINAL_DISPATCH = b'''run_remote_script() {
    local url="$1"
    shift
    local tmp
    tmp=$(mktemp /tmp/aio_remote_script.XXXXXX) || { err "mktemp failed"; return 1; }
    fetch "$url" "$tmp" || { rm -f "$tmp"; return 1; }
    chmod +x "$tmp"
    "$tmp" "$@"
    local rc=$?
    rm -f "$tmp"
    return $rc
}
'''


def _validate_original_aio(data: bytes) -> str:
    if type(data) is not bytes:
        raise TypeError('AIO must be immutable bytes')
    digest = hashlib.sha256(data).hexdigest()
    if digest != _PINNED_AIO_SHA256:
        raise RuntimeError(f'unpinned AIO sha256: {digest}')
    if (data.count(_ORIGINAL_DISPATCH) != 1 or
            len(re.findall(rb'(?m)^run_remote_script\(\) \{', data)) != 1):
        raise RuntimeError('AIO dispatch substitution not unique/exact')
    return digest


def _bind_dispatch(data: bytes, bunny_fd: int) -> bytes:
    # Branch is before mktemp/fetch and returns the child's status. There is
    # no re-download/fallback on failure. FD is a bound integer, not env input.
    branch = (
        '    if [ "$url" = "$BUNNYBOX_INSTALLER" ]; then\n'
        f'        /bin/bash --noprofile --norc /proc/self/fd/{bunny_fd} "$@"\n'
        '        return $?\n'
        '    fi\n'
    ).encode('ascii')
    replacement = _ORIGINAL_DISPATCH.replace(b'    local tmp\n', branch + b'    local tmp\n', 1)
    return data.replace(_ORIGINAL_DISPATCH, replacement, 1)


class SealedSession(AbstractContextManager):
    """Own original-hash -> sealed derived AIO -> same sealed BunnyBox FD.

    run() takes no argv/environment/FD override. Both FDs are freshly checked
    under their lifecycle locks immediately before Popen. Python in-process
    memory tampering/raw FD races are not a security boundary. Production
    driver remains CLOSED; tests execute ONLY exact inert dispatch fixtures.
    """
    _aio: SealedArtifact
    _bunnybox: SealedArtifact
    _lock: threading.RLock
    _metadata: Mapping[str, str]

    def __init__(self, *args, **kwargs):
        raise TypeError('use prepare_session')

    @property
    def metadata(self) -> Mapping[str, str]:
        return self._metadata

    def execution_spec(self) -> tuple[tuple[str, ...], tuple[int, ...]]:
        with self._lock, self._aio._lock, self._bunnybox._lock:
            self._aio.verify()
            self._bunnybox.verify()
            return (('/bin/bash', '--noprofile', '--norc',
                     f'/proc/self/fd/{self._aio._fd}'),
                    (self._aio._fd, self._bunnybox._fd))

    def run(self, *, timeout: float = 30) -> subprocess.CompletedProcess[bytes]:
        environment = clean_environment()
        with self._lock, self._aio._lock, self._bunnybox._lock:
            argv, passed = self.execution_spec()
            return subprocess.run(argv, pass_fds=passed, close_fds=True,
                                  env=environment, capture_output=True,
                                  timeout=timeout)

    def close(self) -> None:
        with self._lock:
            try:
                self._aio.close()
            finally:
                self._bunnybox.close()

    def __enter__(self) -> SealedSession:
        self.execution_spec()
        return self

    def __exit__(self, *args) -> None:
        self.close()


def prepare_session(aio_data: bytes, bunnybox_data: bytes) -> SealedSession:
    """Verify exact pinned original before deriving a sealed dispatch copy.

    The upstream file is never edited. All three SHA-256 identities are
    recorded. An unknown original/BunnyBox or changed/duplicate substitution
    fails closed without spawning or leaving any owned descriptors behind.
    """
    original_digest = _validate_original_aio(aio_data)
    bunnybox = prepare_bunnybox(bunnybox_data)
    aio = None
    try:
        aio = SealedArtifact._create(_bind_dispatch(aio_data, bunnybox.fileno()))
        session = object.__new__(SealedSession)
        session._lock = threading.RLock()
        session._aio = aio
        session._bunnybox = bunnybox
        session._metadata = MappingProxyType({
            'aio_original_sha256': original_digest,
            'aio_derived_sha256': aio.sha256,
            'bunnybox_sha256': bunnybox.sha256,
        })
        session.execution_spec()
        return session
    except BaseException:
        if aio is not None:
            aio.close()
        bunnybox.close()
        raise

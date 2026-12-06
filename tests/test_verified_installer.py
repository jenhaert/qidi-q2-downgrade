"""Inert bytes only; patched test registries are NOT audited provenance."""
import fcntl
import hashlib
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from typing import Any, cast

from q2m import superuser

DUMMY_A = b"#!/bin/bash\nprintf 'DUMMY_A\\n'\n"
DUMMY_B = b"#!/bin/bash\nprintf 'DUMMY_B\\n'\n"


def permitted_inert_fd(fd, passed):
    """SafetyRunner allowlist: exact dummy bytes, sealed, inherited FD only."""
    from q2m import verified_installer as vi
    required = vi._required_seals()
    if fd not in passed or len(set(passed)) != len(passed):
        return False
    for candidate in passed:
        if fcntl.fcntl(candidate, vi._seal_constant('F_GET_SEALS')) & required != required:
            return False
    data = os.pread(fd, 1000000, 0)
    if data == DUMMY_A:
        return passed == (fd,)
    # Exact inert dispatch scripts only, independently built in this test.
    # This TEST ONLY registry is not provenance/audit of any installer.
    for bunny_fd in passed:
        branch = ('    if [ "$url" = "$BUNNYBOX_INSTALLER" ]; then\n'
                  f'        /bin/bash --noprofile --norc /proc/self/fd/{bunny_fd} "$@"\n'
                  '        return $?\n'
                  '    fi\n').encode()
        for fixture in (INERT_AIO, INERT_AIO_CLOSED_CHILD):
            expected = fixture.replace(b'    local tmp\n', branch + b'    local tmp\n', 1)
            if (data == expected and passed == (fd, bunny_fd) and
                    os.pread(bunny_fd, 1000000, 0) == DUMMY_A):
                return True
    return False


class VerifiedArtifactTests(unittest.TestCase):
    def test_hash_to_exact_sealed_fd_survives_source_replacement(self):
        # Fail as an assertion (not an import error) until the feature exists.
        self.assertTrue(hasattr(superuser, 'prepare_bunnybox'),
                        'missing immutable hash-to-exec preparation seam')
        from q2m import verified_installer as vi
        with patch.object(vi, '_AUDITED_BUNNYBOX',
                          {hashlib.sha256(DUMMY_A).hexdigest(): 'TEST ONLY'}):
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / 'source.sh'
                source.write_bytes(DUMMY_A)
                with superuser.prepare_bunnybox(source.read_bytes()) as artifact:
                    source.write_bytes(DUMMY_B)
                    argv, passed = artifact.execution_spec()
                    self.assertEqual(argv[0], '/bin/bash')
                    self.assertEqual(passed, (artifact.fileno(),))
                    self.assertEqual(os.pread(passed[0], 4096, 0), DUMMY_A)
                    import subprocess
                    result = subprocess.run(argv, pass_fds=passed,
                                            env=vi.clean_environment(),
                                            capture_output=True, timeout=2)
                    self.assertEqual((result.returncode, result.stdout), (0, b'DUMMY_A\n'))
                    for action in (lambda: os.pwrite(passed[0], DUMMY_B, 0),
                                   lambda: os.ftruncate(passed[0], 0),
                                   lambda: os.ftruncate(passed[0], 1000)):
                        with self.assertRaises(OSError):
                            action()
                    fd = passed[0]
                with self.assertRaises(OSError):
                    os.fstat(fd)
                with self.assertRaises(RuntimeError):
                    artifact.execution_spec()
                artifact.close()
        with self.assertRaisesRegex(RuntimeError, 'unaudited'):
            superuser.prepare_bunnybox(DUMMY_B)

ORIGINAL_DISPATCH = b'''run_remote_script() {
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
INERT_AIO = (
    b'#!/bin/bash\nBUNNYBOX_INSTALLER="inert://bunnybox"\nfetch() { printf "FETCH_FORBIDDEN\\n" >&2; return 91; }\nmktemp() { printf "MKTEMP_FORBIDDEN\\n" >&2; return 92; }\nerr() { printf "%s\\n" "$*" >&2; }\n'
    + ORIGINAL_DISPATCH
    + b'run_remote_script "$BUNNYBOX_INSTALLER"\n'
)
INERT_AIO_CLOSED_CHILD = INERT_AIO.replace(
    b'run_remote_script "$BUNNYBOX_INSTALLER"\n',
    b'for ((fd=3;fd<64;fd++)); do eval "exec ${fd}<&-"; done\n'
    b'run_remote_script "$BUNNYBOX_INSTALLER"\n',
)


class SealedDispatchTests(unittest.TestCase):
    def test_actual_dispatch_uses_sealed_A_after_source_swap_without_fetch(self):
        from q2m import verified_installer as vi
        self.assertTrue(hasattr(superuser, 'prepare_session'),
                        'missing sealed session that binds the actual AIO dispatch')
        with patch.object(vi, '_AUDITED_BUNNYBOX',
                          {hashlib.sha256(DUMMY_A).hexdigest(): 'TEST ONLY'}), \
             patch.object(vi, '_PINNED_AIO_SHA256', hashlib.sha256(INERT_AIO).hexdigest()):
            with tempfile.TemporaryDirectory() as directory:
                source = Path(directory) / 'source.sh'
                source.write_bytes(DUMMY_A)
                aio_source = Path(directory) / 'aio.sh'
                aio_source.write_bytes(INERT_AIO)
                with superuser.prepare_session(aio_source.read_bytes(), source.read_bytes()) as session:
                    source.write_bytes(DUMMY_B)
                    aio_source.write_bytes(DUMMY_B)
                    with patch.dict(os.environ, {'BASH_ENV': str(source), 'ENV': str(source),
                                                 'SHELLOPTS': 'xtrace', 'BASH_FUNC_fetch%%': '() { false; }'}):
                        result = session.run(timeout=2)
                    self.assertEqual((result.returncode, result.stdout, result.stderr),
                                     (0, b'DUMMY_A\n', b''))
                    argv, passed = session.execution_spec()
                    self.assertEqual(len(passed), 2)
                    self.assertEqual(os.pread(passed[1], 10000, 0), DUMMY_A)
                    self.assertEqual(session.metadata['aio_original_sha256'], hashlib.sha256(INERT_AIO).hexdigest())
                    self.assertEqual(session.metadata['aio_derived_sha256'], hashlib.sha256(os.pread(passed[0], 100000, 0)).hexdigest())
                    self.assertEqual(session.metadata['bunnybox_sha256'], hashlib.sha256(DUMMY_A).hexdigest())


class SessionSafetyTests(unittest.TestCase):
    def setUp(self):
        from q2m import verified_installer as vi
        self.vi = vi
        self.enterContext(patch.object(vi, '_AUDITED_BUNNYBOX',
                                       {hashlib.sha256(DUMMY_A).hexdigest(): 'TEST ONLY'}))
        self.enterContext(patch.object(vi, '_PINNED_AIO_SHA256',
                                       hashlib.sha256(INERT_AIO).hexdigest()))

    def test_unknown_bunny_or_original_hash_fails_before_allocation_or_spawn(self):
        for aio, bunny, expected in ((INERT_AIO, DUMMY_B, 'unaudited'),
                                     (INERT_AIO + b'# drift\n', DUMMY_A, 'unpinned')):
            with self.subTest(expected=expected), \
                 patch.object(self.vi.SealedArtifact, '_create') as allocate, \
                 patch('subprocess.Popen') as spawn:
                with self.assertRaisesRegex(RuntimeError, expected):
                    superuser.prepare_session(aio, bunny)
                allocate.assert_not_called()
                spawn.assert_not_called()
        for aio, bunny in ((bytearray(INERT_AIO), DUMMY_A),
                            (INERT_AIO, bytearray(DUMMY_A))):
            with self.assertRaises(TypeError):
                cast(Any, superuser.prepare_session)(aio, bunny)

    def test_changed_missing_or_duplicate_substitution_refused_even_under_test_pin(self):
        variants = (INERT_AIO.replace(b'    local tmp\n', b'    local tmp_other\n'),
                    INERT_AIO.replace(ORIGINAL_DISPATCH, b''),
                    INERT_AIO + ORIGINAL_DISPATCH)
        for source in variants:
            with self.subTest(source=source), \
                 patch.object(self.vi, '_PINNED_AIO_SHA256', hashlib.sha256(source).hexdigest()), \
                 patch.object(self.vi.SealedArtifact, '_create') as allocate, \
                 patch('subprocess.Popen') as spawn:
                with self.assertRaisesRegex(RuntimeError, 'substitution'):
                    superuser.prepare_session(source, DUMMY_A)
                allocate.assert_not_called()
                spawn.assert_not_called()

    def test_both_artifacts_are_sealed_and_metadata_is_read_only(self):
        with superuser.prepare_session(INERT_AIO, DUMMY_A) as session:
            _, passed = session.execution_spec()
            for fd in passed:
                for mutate in (lambda: os.pwrite(fd, DUMMY_B, 0),
                               lambda: os.ftruncate(fd, 0),
                               lambda: os.ftruncate(fd, 1000000)):
                    with self.assertRaises(OSError):
                        mutate()
            import operator
            with self.assertRaises(TypeError):
                operator.setitem(cast(Any, session.metadata), 'bunnybox_sha256', 'fake')
            for overrides in ({'env': {}}, {'argv': ['/bin/false']}, {'pass_fds': ()}):
                with self.assertRaises(TypeError):
                    getattr(session, 'run')(**overrides)
        for fd in passed:
            with self.assertRaises(OSError):
                os.fstat(fd)
        with self.assertRaises(RuntimeError):
            session.run()
        session.close()

    def test_both_fds_revalidated_at_start_not_cached_from_execution_spec(self):
        for index in (0, 1):
            for state in ('closed', 'reused', 'bogus'):
                with self.subTest(index=index, state=state):
                    session = superuser.prepare_session(INERT_AIO, DUMMY_A)
                    _, passed = session.execution_spec()
                    target = (session._aio, session._bunnybox)[index]
                    fd = passed[index]
                    os.close(fd)
                    foreign = None
                    try:
                        if state == 'reused':
                            foreign = os.memfd_create('foreign-sealed-fd', os.MFD_CLOEXEC | os.MFD_ALLOW_SEALING)
                            os.write(foreign, DUMMY_A)
                            fcntl.fcntl(foreign, self.vi._seal_constant('F_ADD_SEALS'), self.vi._required_seals())
                            if foreign != fd:
                                os.dup2(foreign, fd)
                                os.close(foreign)
                                foreign = fd
                        elif state == 'bogus':
                            target._fd = 1000000000
                        with patch('subprocess.Popen') as spawn:
                            with self.assertRaisesRegex(RuntimeError, 'artifact'):
                                session.run(timeout=2)
                            spawn.assert_not_called()
                        session.close()
                        if foreign is not None:
                            # Cleanup must not close a reused foreign descriptor.
                            os.fstat(foreign)
                    finally:
                        session.close()
                        if foreign is not None:
                            os.close(foreign)

    def test_no_fd_leaks_on_success_or_prepare_spawn_failure(self):
        before = set(os.listdir('/proc/self/fd'))
        for _ in range(5):
            with superuser.prepare_session(INERT_AIO, DUMMY_A) as session:
                self.assertEqual(session.run(timeout=2).stdout, b'DUMMY_A\n')
        with patch.object(self.vi, '_bind_dispatch', side_effect=RuntimeError('derive failed')):
            with self.assertRaisesRegex(RuntimeError, 'derive failed'):
                superuser.prepare_session(INERT_AIO, DUMMY_A)
        real_create = self.vi.SealedArtifact._create
        with patch.object(self.vi.SealedArtifact, '_create',
                          side_effect=[real_create(DUMMY_A), OSError('second seal failed')]):
            with self.assertRaisesRegex(OSError, 'second seal failed'):
                superuser.prepare_session(INERT_AIO, DUMMY_A)
        with patch('subprocess.Popen', side_effect=OSError('spawn failed')):
            with self.assertRaisesRegex(OSError, 'spawn failed'):
                with superuser.prepare_session(INERT_AIO, DUMMY_A) as session:
                    session.run(timeout=2)
        self.assertEqual(set(os.listdir('/proc/self/fd')), before)

    def test_real_kernel_seal_failure_is_not_replaced_by_mutable_fallback(self):
        before = set(os.listdir('/proc/self/fd'))
        with patch.object(self.vi.fcntl, 'fcntl', side_effect=OSError('no kernel seals')), \
             patch('subprocess.Popen') as spawn:
            with self.assertRaisesRegex(OSError, 'no kernel seals'):
                superuser.prepare_session(INERT_AIO, DUMMY_A)
            spawn.assert_not_called()
        self.assertEqual(set(os.listdir('/proc/self/fd')), before)

    def test_real_pinned_aio_prepared_read_only_never_executed(self):
        import subprocess
        original = subprocess.check_output([
            'git', '-C', '/var/home/jensh/QIDI-Q2-Research/Qidi-Q2-superuser',
            'show', 'b7d88e7:Q2/aio_menu.sh'])
        with patch.object(self.vi, '_PINNED_AIO_SHA256',
                          'edef7297430c09b54cf73ef6fae365a27c3653cd7cbf95627340af847a53bceb'):
            with superuser.prepare_session(original, DUMMY_A) as session:
                argv, passed = session.execution_spec()
                derived = os.pread(passed[0], 1000000, 0)
                bunny_fd = passed[1]
                branch = ('    if [ "$url" = "$BUNNYBOX_INSTALLER" ]; then\n'
                          f'        /bin/bash --noprofile --norc /proc/self/fd/{bunny_fd} "$@"\n'
                          '        return $?\n'
                          '    fi\n').encode()
                self.assertEqual(derived, original.replace(
                    ORIGINAL_DISPATCH, ORIGINAL_DISPATCH.replace(
                        b'    local tmp\n', branch + b'    local tmp\n', 1), 1))
                self.assertNotEqual(session.metadata['aio_original_sha256'],
                                    session.metadata['aio_derived_sha256'])
                self.assertFalse(permitted_inert_fd(passed[0], passed),
                                 'SafetyRunner must never allow actual AIO bytes')


    def test_failed_sealed_child_does_not_fall_back_to_download(self):
        with patch.object(self.vi, '_PINNED_AIO_SHA256',
                          hashlib.sha256(INERT_AIO_CLOSED_CHILD).hexdigest()):
            with superuser.prepare_session(INERT_AIO_CLOSED_CHILD, DUMMY_A) as session:
                self.assertLess(session.execution_spec()[1][1], 64)
                result = session.run(timeout=2)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b'')
                self.assertIn(b'/proc/self/fd/', result.stderr)
                self.assertNotIn(b'FETCH_FORBIDDEN', result.stderr)
                self.assertNotIn(b'MKTEMP_FORBIDDEN', result.stderr)

    def test_missing_python_names_do_not_qualify_unknown_abi_or_non_linux(self):
        with patch.object(self.vi.fcntl, 'F_SEAL_WRITE', None, create=True):
            with patch.object(self.vi.platform, 'machine', return_value='unknown-abi'):
                with self.assertRaisesRegex(RuntimeError, 'unqualified'):
                    self.vi._required_seals()
            with patch.object(self.vi.sys, 'platform', 'not-linux'):
                with self.assertRaisesRegex(RuntimeError, 'Linux'):
                    self.vi._required_seals()

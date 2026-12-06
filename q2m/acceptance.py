"""Bound manual end acceptance, not automatic or physical hardware proof.

The only trust roots are verified_installer's pinned/audited registries.
Laboratory trust-root substitutions qualify this mechanism, never a device.
"""
import copy
import hashlib
import json
import os
import stat
import uuid
from pathlib import Path
from typing import NoReturn
from .restore_snapshot import Snapshot
from . import migrate_data, verified_installer as vi

CHECKS = ('boot', 'display', 'wlan', 'ssh', 'mcu_identify', 'klipper_health',
          'filament', 'test_print', 'superuser', 'bunnybox', 'mmu', 'helix',
          'wizard', 'aio_snapshot', 'revert')


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def fail(message) -> NoReturn:
    from .migrate import DiagnosticHalt
    raise DiagnosticHalt('acceptance: ' + message)


def complete(engine):
    from .migrate import STEP_ORDER
    if engine.progress.is_done('restored') or not all(engine.progress.is_done(s) for s in STEP_ORDER):
        fail('complete, non-restored migration required')


def session(engine):
    p = engine.progress
    value = p.data.get('installer_session')
    if not isinstance(value, dict):
        fail('verified installer session required')
    if value.get('binding') != p.binding or value.get('snapshot') != p.data.get('snapshot'):
        fail('installer session target/run/snapshot mismatch')
    hashes = value.get('hashes', {})
    if (hashes.get('aio_original_sha256') != vi._PINNED_AIO_SHA256 or
            hashes.get('bunnybox_sha256') not in vi._AUDITED_BUNNYBOX or
            not isinstance(hashes.get('aio_derived_sha256'), str) or
            len(hashes['aio_derived_sha256']) != 64 or
            any(c not in '0123456789abcdef' for c in hashes['aio_derived_sha256'])):
        fail('unaudited installer session')
    if not value.get('id'):
        fail('installer session identity missing')
    return value


def record_session(engine, sealed):
    complete(engine)
    if engine.progress.data.get('acceptance') or engine.progress.is_done('finalized'):
        fail('accepted installer session cannot be replaced')
    if type(sealed) is not vi.SealedSession:
        fail('real sealed session required')
    sealed.execution_spec()  # rechecks actual seals and bytes; no execution
    value = {'binding': engine.progress.binding, 'snapshot': engine.progress.data['snapshot'],
             'id': str(uuid.uuid4()), 'hashes': dict(sealed.metadata)}
    engine.progress.data['installer_session'] = value
    session(engine)
    engine.progress.data.pop('acceptance_candidate', None)
    engine.progress.save()
    return copy.deepcopy(value)


def machine_state(engine):
    from .migrate import (MCU_TARGETS, SANDBOX, MODERN_HOME, LEGACY_HOME,
                          LEGACY_UNITS, SERVICES_TO_STOP, MODERN_DISABLED_MASKED)
    from .superuser import verify_installation
    h = engine.host
    complete(engine)
    trusted = session(engine)
    if h.exists(MODERN_HOME) or h.is_symlink(LEGACY_HOME) or not h.is_dir(LEGACY_HOME):
        fail('legacy layout drift')
    if h.package_version('qidi-q2-system') != '1.1.1' or h.package_version('qd-q2-system') is not None:
        fail('package drift')
    checks = verify_installation(h, strict=True)
    if not all(c['ok'] for c in checks):
        fail('Superuser machine checks failed: ' + ', '.join(c['name'] for c in checks if not c['ok']))
    original = h.read_file('/home/mks/aio_menu.sh')
    if isinstance(original, str): original = original.encode()
    if vi._validate_original_aio(original) != trusted['hashes']['aio_original_sha256']:
        fail('installed AIO mismatch')
    versions = engine._identified_versions()
    if versions != MCU_TARGETS:
        fail('MCU drift after acceptance')
    serials = engine.flasher.serial_listing()
    main = migrate_data.detect_mainboard_serial(serials)
    if not main or len(serials) != 2 or not all(isinstance(s, str) and s.strip() for s in serials):
        fail('MCU serial Identify unavailable')
    expected = migrate_data.generate_mcu_id_cfg(main)
    if h.read_text('/home/mks/printer_data/config/MCU_ID.cfg') != expected:
        fail('MCU_ID config mismatch')
    units = sorted(set(LEGACY_UNITS + SERVICES_TO_STOP + MODERN_DISABLED_MASKED + ('helixscreen',)))
    services = {u: [h.service_active(u), h.service_enabled(u)] for u in units}
    for u in ('klipper', 'moonraker', 'helixscreen'):
        if services[u] != ['active', 'enabled']:
            fail('required service unhealthy: ' + u)
    if services['makerbase-client'][0] != 'inactive':
        fail('stock display still active')
    for u in MODERN_DISABLED_MASKED:
        if services[u][1] != 'masked': fail('modern service mask drift: ' + u)
    nodes = {}
    paths, _ = engine._recovery_scope()
    def visit(path, recurse=True):
        if path in nodes: return
        target = Path(h.abs(path))
        if not os.path.lexists(target):
            nodes[path] = ['absent']; return
        info = target.lstat()
        meta = [stat.S_IMODE(info.st_mode), info.st_uid, info.st_gid]
        if stat.S_ISLNK(info.st_mode):
            nodes[path] = ['link', os.readlink(target), meta]
        elif stat.S_ISDIR(info.st_mode):
            nodes[path] = ['dir', meta]
            if recurse:
                for child in sorted(target.iterdir()): visit(path.rstrip('/') + '/' + child.name)
        elif stat.S_ISREG(info.st_mode):
            nodes[path] = ['file', hashlib.sha256(target.read_bytes()).hexdigest(), meta]
        else: fail('unsupported accepted node: ' + path)
    for path in sorted(paths): visit(path, paths[path])
    return digest({'nodes': nodes, 'services': services, 'versions': versions, 'serials': serials})


def backup(engine):
    from .migrate import SANDBOX
    Snapshot(engine.host, SANDBOX, engine.progress).load()
    engine._verify_modern_backup_tree(SANDBOX + '/qidi')


def candidate(engine):
    complete(engine)
    if engine.progress.data.get('acceptance') or engine.progress.is_done('finalized'):
        fail('acceptance is immutable; candidate cannot be reused')
    backup(engine)
    value = {'schema': 1, 'binding': engine.progress.binding,
             'snapshot': engine.progress.data['snapshot'],
             'installer_session': copy.deepcopy(session(engine)),
             'state_digest': machine_state(engine), 'token': str(uuid.uuid4())}
    engine.progress.data['acceptance_candidate'] = copy.deepcopy(value)
    engine.progress.save()
    return value


def evidence_valid(evidence):
    if not isinstance(evidence, dict): fail('manual evidence required')
    if not isinstance(evidence.get('operator'), str) or not evidence['operator'].strip():
        fail('nonempty physical operator identity/reference required')
    checks = evidence.get('checks')
    if not isinstance(checks, dict): fail('manual checks required')
    for name in CHECKS:
        entry = checks.get(name)
        if (not isinstance(entry, dict) or entry.get('ok') is not True or
                not isinstance(entry.get('evidence'), str) or not entry['evidence'].strip()):
            fail('explicit successful manual evidence required: ' + name)


def record(engine, evidence, approve):
    complete(engine)
    if approve is not True: fail('explicit boolean approval required')
    if engine.progress.data.get('acceptance'): fail('acceptance already recorded; token consumed')
    evidence_valid(evidence)
    pending = engine.progress.data.get('acceptance_candidate')
    if not isinstance(pending, dict): fail('current candidate required')
    for key, value in pending.items():
        if evidence.get(key) != value: fail('candidate binding/token mismatch: ' + key)
    backup(engine)
    if evidence['installer_session'] != session(engine) or evidence['state_digest'] != machine_state(engine):
        fail('stale candidate state or installer session')
    value = {'kind': 'MANUAL OPERATOR ATTESTATION — NOT HARDWARE PROOF',
             'evidence': copy.deepcopy(evidence), 'digest': digest(evidence)}
    engine.progress.data['acceptance'] = value
    engine.progress.data.pop('acceptance_candidate', None)
    engine.progress.save()
    return copy.deepcopy(value)


def validate(engine):
    complete(engine)
    value = engine.progress.data.get('acceptance')
    if not isinstance(value, dict): fail('complete bound manual acceptance required')
    evidence = value.get('evidence')
    evidence_valid(evidence)
    if (value.get('digest') != digest(evidence) or evidence.get('schema') != 1 or
            evidence.get('binding') != engine.progress.binding or
            evidence.get('snapshot') != engine.progress.data.get('snapshot') or
            evidence.get('installer_session') != session(engine) or not evidence.get('token')):
        fail('acceptance binding/digest mismatch')
    engine._verify_firmware_images()
    if evidence.get('state_digest') != machine_state(engine): fail('accepted state drift')
    return value

"""Read-only, phase-aware postconditions for the concrete LocalHost lab."""
from pathlib import Path
import os
from . import migrate_data
from .restore_snapshot import Snapshot, InvalidSnapshot
from .host import HostConnectionError


def revalidate(engine, *, finalized=False):
    # Lazy import avoids coupling the engine constructor to this checker.
    from .migrate import (DiagnosticHalt, STEP_ORDER, SANDBOX, MODERN_HOME,
                          LEGACY_HOME, LEGACY_UNITS, MODERN_DISABLED_MASKED,
                          SERVICES_TO_STOP, MCU_TARGETS)
    host, progress = engine.host, engine.progress
    done = progress.is_done
    try:
        steps = list(progress.data['steps'])
        ordered = [s for s in steps if s in STEP_ORDER]
        if (ordered != list(STEP_ORDER[:len(ordered)]) or
                set(steps) - set(STEP_ORDER) - {'finalized', 'restored'} or
                (done('finalized') and len(ordered) != len(STEP_ORDER))):
            raise DiagnosticHalt('journal done steps are not a consistent prefix')
        # Never trust a previous preflight hash, including on an all-done run.
        engine._verify_firmware_images()
        if not ordered:
            return
        if progress.data.get('acceptance') is not None:
            from . import acceptance
            acceptance.validate(engine)
            if not finalized:
                acceptance.backup(engine)
            return
        snapshot = None
        if not finalized and (done('stage_services') or progress.data.get('snapshot') is not None):
            snapshot = Snapshot(host, SANDBOX, progress).load()
        if snapshot is None and not finalized:
            engine._step_preflight()
        if done('backup_structure') and not finalized:
            engine._verify_modern_backup_tree(SANDBOX + '/qidi')
            if host.exists(MODERN_HOME):
                raise DiagnosticHalt('done backup_structure: modern source reappeared')
        if done('structure_swap'):
            if host.is_symlink(LEGACY_HOME) or not host.is_dir(LEGACY_HOME):
                raise DiagnosticHalt('done structure_swap: /home/mks is not a real directory')
        if done('stage_services'):
            for unit in SERVICES_TO_STOP:
                if host.service_active(unit) != 'inactive':
                    raise DiagnosticHalt('done stage_services: service no longer stopped: ' + unit)
        if snapshot:
            actual = engine._verify_mcu_baseline(snapshot['mcus'], allow_legacy=done('data_conversion'))
            for role in ('mainboard', 'toolhead'):
                observed = 'mcu_flash.' + role + '.identified'
                if done('mcu_flash') or observed in progress.data['intents']:
                    if actual[role] != MCU_TARGETS[role]:
                        raise DiagnosticHalt('MCU drift after confirmed flash: ' + role)
        elif finalized:
            engine._validate_state()

        expected = {}
        def node(path):
            if path.is_symlink():
                return ('link', os.readlink(path))
            if path.is_dir():
                return ('dir', None)
            return ('file', path.read_bytes())
        def tree(source, dest):
            source = Path(source)
            result = {dest: node(source)}
            for root, dirs, files in os.walk(source, followlinks=False):
                for name in dirs + files:
                    p = Path(root) / name
                    result[dest.rstrip('/') + '/' + p.relative_to(source).as_posix()] = node(p)
            return result
        def apply(phase, changes):
            if done(phase):
                expected.update({p: {value} for p, value in changes.items()})
            elif ordered and STEP_ORDER[len(ordered)] == phase:
                # A pending step can have partially applied after response loss.
                # Only its exact final values may replace earlier installed data.
                for p, value in changes.items():
                    if p in expected:
                        expected[p].add(value)
        if done('install_legacy_tree'):
            changes = tree(engine.refs['legacy_tree'], LEGACY_HOME)
            if engine.refs.get('factory_complement'):
                changes.update(tree(engine.refs['factory_complement'], ''))
                changes.pop('', None)
            apply('install_legacy_tree', changes)
        if done('package_switch'):
            if host.package_version('qidi-q2-system') != '1.1.1' or host.package_version('qd-q2-system') is not None:
                raise DiagnosticHalt('done package_switch: package state drift')
        if done('package_switch'):
            changes = {'/etc/systemd/system/' + p.name: node(p)
                       for p in Path(engine.refs['units_dir']).glob('*.service')}
            changes.update({LEGACY_HOME + '/printer_data/systemd/' + p.name: node(p)
                            for p in Path(engine.refs['env_dir']).glob('*.env')})
            apply('services_legacy', changes)
        if done('services_legacy'):
            for unit in LEGACY_UNITS:
                if host.service_enabled(unit) != 'enabled':
                    raise DiagnosticHalt('done services_legacy: not enabled: ' + unit)
            for unit in MODERN_DISABLED_MASKED:
                if host.service_enabled(unit) != 'masked':
                    raise DiagnosticHalt('done services_legacy: not masked: ' + unit)
            if host.exists('/etc/systemd/system/algo_app.service') and host.service_enabled('algo_app') != 'enabled':
                raise DiagnosticHalt('done services_legacy: algo_app not enabled')
        if done('users_privileges'):
            uid, gid = engine._legacy_identity()
            if 'mks ALL=(ALL:ALL) ALL' not in host.read_text('/etc/sudoers'):
                raise DiagnosticHalt('done users_privileges: sudo privilege drift')
            plan = migrate_data.convert(Path(SANDBOX + '/qidi/printer_data'), Path(engine.refs['legacy_config_dir']))
            changes = {LEGACY_HOME + '/printer_data/config/' + name:
                       ('file', data.encode() if isinstance(data, str) else data)
                       for name, data in plan['config'].items()}
            database = Path(engine.refs['database'])
            sources = [p for p in database.iterdir() if p.is_file() and p.name != 'factory-saved_variables.cfg'] if database.is_dir() else [database]
            changes.update({LEGACY_HOME + '/printer_data/database/' + p.name: node(p) for p in sources})
            source = Path(host.abs(SANDBOX + '/qidi/printer_data/gcodes'))
            if source.is_dir():
                changes.update(tree(source, LEGACY_HOME + '/printer_data/gcodes'))
            apply('data_conversion', changes)
            if done('data_conversion'):
                for path, recursive in engine._data_paths(plan['config'], [p.name for p in sources]):
                    host.verify_owner(path, uid, gid, recursive=recursive, writable=True)
        if done('mcu_flash'):
            serial = migrate_data.detect_mainboard_serial(engine.flasher.serial_listing())
            if serial is None:
                raise DiagnosticHalt('MCU Identify serial unavailable')
            data = migrate_data.generate_mcu_id_cfg(serial)
            apply('mcu_detect', {LEGACY_HOME + '/printer_data/config/MCU_ID.cfg':
                               ('file', data.encode() if isinstance(data, str) else data)})
        for path, allowed in expected.items():
            target = Path(host.abs(path))
            if not os.path.lexists(target) or node(target) not in allowed:
                raise DiagnosticHalt('done file/type postcondition drift: ' + path)
        if done('validate'):
            engine._validate_state()
    except (InvalidSnapshot, OSError, KeyError, TypeError, ValueError, TimeoutError, IndexError, HostConnectionError) as exc:
        raise DiagnosticHalt('resume postconditions: ' + str(exc)) from exc

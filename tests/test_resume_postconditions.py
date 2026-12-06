"""Phase 3d: fresh journal, durable MCU model, read-only skip checks."""
import copy
from unittest.mock import patch
from q2m import migrate
from q2m.host import HostConnectionError
from q2m.progress import Progress
from test_migrate_engine import EngineTestBase


class DeviceState:
    """Durable state independent of adapter lifetime, using original simulator."""
    def __init__(self, path, initial=None):
        import json
        self.path = path
        if initial is not None:
            path.write_text(json.dumps(initial))
        self.model = migrate.SimulatedFlasher(state=json.loads(path.read_text()))
        self.flash_log = self.model.flash_log
        self.bootloader_writes = self.model.bootloader_writes
        self.fail: type[Exception] | None = None
        self.images = []

    def version(self, role):
        return self.model.version(role)

    def serial_listing(self):
        return self.model.serial_listing()

    def flash_image(self, role, image, *, expected_sha256, target_version):
        import hashlib, json
        assert isinstance(image, bytes)
        assert hashlib.sha256(image).hexdigest() == expected_sha256
        self.images.append(image)
        result = self.model.flash(role, expected_sha256, target_version)
        self.path.write_text(json.dumps(self.model.state))
        if self.fail:
            raise self.fail('applied; ACK lost')
        return result


class ResumePostconditionsTests(EngineTestBase):
    def fresh(self, reset=False):
        adapter = migrate.SimulatedFlasher() if reset else migrate.SimulatedFlasher(state=copy.deepcopy(self.flasher.state))
        return migrate.MigrationEngine(self.host, adapter, Progress(self.progress.path), self.engine.refs)

    def before(self, step):
        result = self.engine.run(until=step)
        self.assertEqual(result['status'], 'interrupted', result)

    def guarded(self, engine, finalize=False):
        names = ('remove', 'move', 'mkdir', 'write_file', 'copy_tree', 'copy_within', 'systemctl', 'install_package', 'remove_package', 'set_owner')
        from contextlib import ExitStack
        with ExitStack() as stack:
            for name in names:
                stack.enter_context(patch.object(self.host, name, side_effect=AssertionError('mutation on drift/skip: ' + name)))
            if finalize:
                with self.assertRaises(migrate.DiagnosticHalt):
                    engine.finalize()
            else:
                result = engine.run()
                self.assertEqual(result['status'], 'diagnostic-halt', result)
        self.assertTrue(self.host.exists(migrate.SANDBOX))

    def test_complete_missing_mcu_id_halts_without_mutation(self):
        self.assertEqual(self.engine.run()['status'], 'complete')
        self.host.remove('/home/mks/printer_data/config/MCU_ID.cfg')
        self.guarded(self.fresh())

    def test_finalize_missing_mcu_id_preserves_snapshot(self):
        self.engine.run()
        self.host.remove('/home/mks/printer_data/config/MCU_ID.cfg')
        self.guarded(self.fresh(), finalize=True)

    def test_complete_reset_device_halts_no_reflash(self):
        self.engine.run()
        engine = self.fresh(reset=True)
        self.guarded(engine)
        self.assertEqual(engine.flasher.flash_log, [])

    def test_finalize_device_drift_preserves_snapshot(self):
        self.engine.run()
        self.flasher.state['toolhead']['version'] = 'foreign'
        self.guarded(self.fresh(), finalize=True)

    def test_every_prefix_resumes_and_complete_skip_never_stops(self):
        for step in migrate.STEP_ORDER[1:]:
            engine = self.fresh()
            result = engine.run(until=step)
            self.flasher.state = copy.deepcopy(engine.flasher.state)
            self.assertEqual(result['status'], 'interrupted', (step, result))
        engine = self.fresh()
        self.assertEqual(engine.run()['status'], 'complete')
        with patch.object(self.host, 'systemctl', side_effect=AssertionError('skip stopped service')):
            self.assertEqual(engine.run()['status'], 'complete')

    def test_partial_missing_snapshot_halts_before_writes(self):
        self.before('install_legacy_tree')
        self.host.remove(migrate.SANDBOX + '/baseline.json')
        self.guarded(self.fresh())

    def test_complete_corrupt_snapshot_halts_and_finalize_refuses(self):
        self.engine.run()
        self.host.write_file(migrate.SANDBOX + '/baseline.json', '{}')
        self.guarded(self.fresh())
        self.guarded(self.fresh(), finalize=True)

    def test_partial_backup_drift_halts_without_mutation(self):
        self.before('structure_swap')
        self.host.write_file(migrate.SANDBOX + '/qidi/printer_data/gcodes/job.gcode', 'drift')
        self.guarded(self.fresh())

    def test_complete_backup_drift_halts_and_finalize_refuses(self):
        self.engine.run()
        self.host.remove(migrate.SANDBOX + '/qidi/printer_data/gcodes/job.gcode')
        self.guarded(self.fresh())
        self.guarded(self.fresh(), finalize=True)

    def test_firmware_changed_after_preflight_halts(self):
        self.before('stage_services')
        (self.refs / 'QD_Q2_MCU').write_bytes(b'changed firmware')
        with patch.object(self.host, 'systemctl', side_effect=AssertionError('must not stop')):
            result = self.fresh().run()
        self.assertEqual(result['status'], 'diagnostic-halt', result)
        self.assertFalse(self.host.exists(migrate.SANDBOX))

    def test_out_of_order_done_halts(self):
        self.before('stage_services')
        self.progress.done('data_conversion')
        with patch.object(self.host, 'systemctl', side_effect=AssertionError('must not stop')):
            result = self.fresh().run()
        self.assertEqual(result['status'], 'diagnostic-halt', result)

    def test_partial_installed_file_drift_halts(self):
        self.before('package_switch')
        self.host.write_file('/home/mks/klipper/klippy/klippy.py', 'foreign')
        self.guarded(self.fresh())

    def test_partial_package_drift_halts(self):
        self.before('services_legacy')
        self.host.install_package('qidi-q2-system', 'wrong')
        self.guarded(self.fresh())

    def test_partial_unit_drift_halts(self):
        self.before('users_privileges')
        self.host.write_file('/etc/systemd/system/klipper.service', 'foreign')
        self.guarded(self.fresh())

    def test_partial_privilege_drift_halts(self):
        self.before('data_conversion')
        self.host.write_file('/etc/sudoers', 'root only')
        self.guarded(self.fresh())

    def test_partial_converted_config_drift_halts(self):
        self.before('mcu_flash')
        self.host.write_file('/home/mks/printer_data/config/printer.cfg', 'foreign')
        self.guarded(self.fresh())

    def test_flash_applied_ack_loss_new_adapter_no_repeat(self):
        self.before('mcu_flash')
        original = self.flasher.flash
        calls = []
        def applied(role, digest, target_version=None):
            calls.append(role)
            result = original(role, digest, target_version)
            if role == 'mainboard':
                raise HostConnectionError('applied flash; ACK lost')
            return result
        with patch.object(self.flasher, 'flash', applied):
            first = self.engine.run()
        self.assertIn(first['status'], ('diagnostic-halt', 'connection-lost'))
        engine = self.fresh()
        self.assertEqual(engine.run()['status'], 'complete')
        self.assertEqual(calls, ['mainboard'])
        self.assertEqual([r for r, _ in engine.flasher.flash_log], ['toolhead'])

    def test_flash_unknown_toolhead_halts_before_mainboard_flash(self):
        self.before('mcu_flash')
        self.flasher.state['toolhead']['version'] = 'foreign'
        engine = self.fresh()
        self.guarded(engine)
        self.assertEqual(engine.flasher.flash_log, [])

    def test_flash_identify_unreachable_halts(self):
        self.before('mcu_flash')
        engine = self.fresh()
        with patch.object(engine.flasher, 'version', side_effect=TimeoutError('Identify unavailable')):
            self.guarded(engine)
        self.assertEqual(engine.flasher.flash_log, [])

    def test_flash_unclear_reset_seam_is_not_new_baseline(self):
        self.before('mcu_flash')
        self.flasher.flash_result = 'unclear'
        self.assertEqual(self.engine.run()['status'], 'diagnostic-halt')
        engine = self.fresh(reset=True)
        self.guarded(engine)
        self.assertEqual(engine.flasher.flash_log, [])

    def test_byte_adapter_timeout_persistent_restart_exact_bytes_no_repeat(self):
        self.before('mcu_flash')
        path = self.tmp / 'device-state.json'
        adapter = DeviceState(path, self.flasher.state)
        adapter.fail = TimeoutError
        engine = migrate.MigrationEngine(self.host, adapter, Progress(self.progress.path), self.engine.refs)
        self.assertEqual(engine.run()['status'], 'diagnostic-halt')
        self.assertEqual(adapter.images, [(self.refs / 'QD_Q2_MCU').read_bytes()])
        restarted = DeviceState(path)
        engine = migrate.MigrationEngine(self.host, restarted, Progress(self.progress.path), self.engine.refs)
        self.assertEqual(engine.run()['status'], 'complete')
        self.assertEqual([r for r, _ in adapter.flash_log + restarted.flash_log], ['mainboard', 'toolhead'])
        self.assertEqual(restarted.images, [(self.refs / 'QD_Q2_THR').read_bytes()])

    def test_flash_applied_with_ack_and_identify_loss_resumes_once(self):
        import json

        self.before('mcu_flash')
        path = self.tmp / 'device-state.json'
        progress_path = self.progress.path
        before = json.loads(progress_path.read_text())
        binding = {key: before[key] for key in ('target', 'run_id')}
        key = 'mcu_flash.mainboard'
        adapter = DeviceState(path, self.flasher.state)
        box_before = copy.deepcopy(adapter.model.state['box'])
        flash = adapter.flash_image
        identify = adapter.version
        identify_losses = []
        adapter.fail = HostConnectionError

        def applied(role, image, *, expected_sha256, target_version):
            record = json.loads(progress_path.read_text())
            self.assertEqual(role, 'mainboard')
            self.assertNotIn('mcu_flash', record['steps'])
            self.assertNotIn(key + '.identified', record['intents'])
            self.assertEqual(record['intents'][key], {
                'binding': binding,
                'snapshot': before['snapshot'],
                'operation': {'role': role,
                              'baseline': migrate.MCU_BASELINE[role],
                              'target': migrate.MCU_TARGETS[role],
                              'sha256': self.engine.refs['firmware_mainboard'][1]},
            })
            return flash(role, image, expected_sha256=expected_sha256,
                         target_version=target_version)

        def version(role):
            if adapter.flash_log:
                identify_losses.append(role)
                raise TimeoutError('post-flash Identify lost')
            return identify(role)

        interrupted = migrate.MigrationEngine(self.host, adapter, Progress(progress_path), self.engine.refs)
        with patch.object(adapter, 'flash_image', applied), patch.object(adapter, 'version', version):
            result = interrupted.run()
        self.assertEqual(result['status'], 'diagnostic-halt', result)
        self.assertIn('post-flash Identify lost', str(result))
        self.assertTrue(identify_losses)
        self.assertEqual(adapter.images, [(self.refs / 'QD_Q2_MCU').read_bytes()])
        pending = json.loads(progress_path.read_text())
        self.assertNotIn('mcu_flash', pending['steps'])
        self.assertEqual({k for k in pending['intents'] if k.startswith('mcu_flash.')}, {key})

        restarted = DeviceState(path)
        self.assertEqual(restarted.version('mainboard'), migrate.MCU_TARGETS['mainboard'])
        self.assertEqual(restarted.version('toolhead'), migrate.MCU_BASELINE['toolhead'])
        resumed = migrate.MigrationEngine(self.host, restarted, Progress(progress_path), self.engine.refs)
        result = resumed.run()
        self.assertEqual(result['status'], 'complete', result)
        self.assertEqual([r for r, _ in adapter.flash_log + restarted.flash_log], ['mainboard', 'toolhead'])
        self.assertEqual(restarted.images, [(self.refs / 'QD_Q2_THR').read_bytes()])
        self.assertEqual(restarted.model.state['box'], box_before)
        self.assertFalse(adapter.bootloader_writes or restarted.bootloader_writes)
        done = json.loads(progress_path.read_text())
        self.assertIn('mcu_flash', done['steps'])
        self.assertEqual(done['intents'][key], pending['intents'][key])
        self.assertEqual(done['intents'][key + '.identified'], {
            'binding': binding, 'snapshot': before['snapshot'],
            'operation': {'role': 'mainboard', 'target': migrate.MCU_TARGETS['mainboard']},
        })

    def test_partial_real_home_drift_halts(self):
        self.before('install_legacy_tree')
        self.host.remove('/home/mks')
        self.host.symlink('/home/qidi', '/home/mks')
        self.guarded(self.fresh())

    def test_partial_snapshot_digest_drift_halts(self):
        self.before('package_switch')
        self.host.write_file(migrate.SANDBOX + '/complete', 'foreign digest')
        self.guarded(self.fresh())

    def test_complete_installed_file_drift_halts_and_finalize_refuses(self):
        self.engine.run()
        self.host.write_file('/usr/local/bin/klipper_mcu', 'foreign')
        self.guarded(self.fresh())
        self.guarded(self.fresh(), finalize=True)

    def test_done_flash_device_drift_halts_before_detect(self):
        self.before('mcu_detect')
        self.flasher.state['mainboard']['version'] = migrate.MCU_BASELINE['mainboard']
        self.guarded(self.fresh())

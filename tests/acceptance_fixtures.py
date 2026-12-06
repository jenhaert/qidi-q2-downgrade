"""LAB ONLY: inert fixtures and manual evidence; never real device signoff."""
import copy
import hashlib
from unittest.mock import patch
from q2m import verified_installer as vi
from test_verified_installer import INERT_AIO, DUMMY_A

CHECKS = ('boot', 'display', 'wlan', 'ssh', 'mcu_identify', 'klipper_health',
          'filament', 'test_print', 'superuser', 'bunnybox', 'mmu', 'helix',
          'wizard', 'aio_snapshot', 'revert')

def prepare_lab_acceptance(case, engine):
    # TEST ONLY trust roots, not audit provenance. No script is executed.
    for key, value in (('_PINNED_AIO_SHA256', hashlib.sha256(INERT_AIO).hexdigest()),
                       ('_AUDITED_BUNNYBOX', {hashlib.sha256(DUMMY_A).hexdigest(): 'TEST ONLY'})):
        p = patch.object(vi, key, value)
        p.start(); case.addCleanup(p.stop)
    host = engine.host
    for path, data in {
        '/home/mks/aio_menu.sh': INERT_AIO,
        '/home/mks/aio_config_backup/printer.cfg': b'nonempty LAB stock snapshot',
        '/home/mks/printer_data/config/aoi.ini': b'LAB AIO',
        '/home/mks/Happy-Hare/mmu.py': b'LAB HH source',
        '/home/mks/printer_data/config/mmu/mmu_parameters.cfg': b'[mmu]',
        '/home/mks/helixscreen/config/settings.json': b'{"lab":true}',
        '/home/mks/printer_data/config/printer.cfg': b'# LAB postSuperuser: BunnyBox + MMU',
        '/home/mks/printer_data/config/gcode_macro.cfg': b'# LAB macros',
        '/home/mks/printer_data/config/saved_variables.cfg': b"[Variables]\nlast_load_slot = 'slot2'\n",
    }.items():
        host.write_file(path, data)
    for service in ('klipper', 'moonraker', 'helixscreen'):
        host.systemctl('enable', service); host.systemctl('start', service)
    host.systemctl('disable', 'makerbase-client'); host.systemctl('stop', 'makerbase-client')
    with vi.prepare_session(INERT_AIO, DUMMY_A) as session:
        engine.record_installer_session(session)
    evidence = engine.acceptance_candidate()
    evidence.update(operator='LAB OPERATOR / NOT DEVICE SIGNOFF',
                    checks={name: {'ok': True, 'evidence': 'LAB ONLY manually supplied ' + name}
                            for name in CHECKS})
    return evidence

def approve_lab(case, engine):
    evidence = prepare_lab_acceptance(case, engine)
    engine.record_acceptance(evidence, approve=True)
    return copy.deepcopy(evidence)

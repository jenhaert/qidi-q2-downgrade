"""printer_data conversion rules for the legacy migration.

Rules from the user's 1.1.1-vs-01.01.02.04 comparison (2026-12-06), each
verified against the extracted references:

- printer.cfg / box configs / macros: use the 1.1.1 package files verbatim —
  the generations load different macros and box configurations.
- saved_variables.cfg: START FROM THE LEGACY DEFAULTS. 1.1.1 defines 117
  keys, 01.01.02.04 only 79 package defaults; even shared keys differ
  semantically (last_load_slot is 'slot-1' in 1.1.1 vs 'slot16' in
  01.01.02.04), so print continuation and the active filament slot are
  initialized from the legacy state. The live 01.01.02.04 file carries
  additional user variables that must NOT be merged key-by-key.
- MCU_ID.cfg: generated AFTER flashing from the actually detected mainboard
  serial, following the factory /root/mcu-id.sh logic
  (usb-Klipper_QIDI_MAIN_* preferred, old stm32f407xx name as fallback).
- gcodes: preserved as-is (both generations use ~/printer_data/gcodes).
- moonraker database: use the legacy state — the identical filename proves
  no schema compatibility.
- region: 'legacy-undeklariert'. The 01.01.02.04 manifest is explicitly NA;
  the official 1.1.1 package has neither a region suffix nor a manifest, and
  the legacy client ships multiple languages plus two QIDI API endpoints —
  no unambiguous region can be derived.
"""

from __future__ import annotations

import re
from pathlib import Path

REGION_POLICY = "legacy-undeklariert"

# Config files taken verbatim from the 1.1.1 package (verified against
# firmware/extracted/Q2_V1.1.1/rootfs-1.1.1/home/mks/printer_data/config/).
LEGACY_CONFIG_FILES = (
    "printer.cfg", "box.cfg", "box1.cfg", "box2.cfg", "box3.cfg", "box4.cfg",
    "gcode_macro.cfg", "drying.conf", "KAMP_Settings.cfg", "moonraker.conf",
    "officiall_filas_list.cfg", "plr.cfg",
)
# The legacy defaults ship as saved_variables.cfg.bak in the 1.1.1 package.
LEGACY_DEFAULTS_FILE = "saved_variables.cfg.bak"
# Generated post-flash from the detected serial (factory mcu-id.sh logic);
# never copied from the modern system.
GENERATED_POST_FLASH = ("MCU_ID.cfg",)

MAINBOARD_SERIAL_PATTERN = "usb-Klipper_QIDI_MAIN_"
MAINBOARD_SERIAL_PATTERN_OLD = "usb-Klipper_stm32f407xx_"


def build_legacy_config(legacy_config_dir: Path) -> dict:
    """Return the target config tree: 1.1.1 files + legacy defaults.

    saved_variables.cfg comes from the legacy defaults (117 keys); MCU_ID.cfg
    is excluded because it is generated after flashing.
    """
    legacy_config_dir = Path(legacy_config_dir)
    result = {}
    missing = []
    for name in LEGACY_CONFIG_FILES:
        source = legacy_config_dir / name
        if source.is_file():
            result[name] = source.read_bytes()
        else:
            missing.append(name)
    defaults = legacy_config_dir / LEGACY_DEFAULTS_FILE
    if defaults.is_file():
        result["saved_variables.cfg"] = defaults.read_bytes()
    else:
        missing.append(LEGACY_DEFAULTS_FILE)
    if missing:
        raise FileNotFoundError(f"legacy config sources missing: {missing}")
    return result


def count_variables(saved_variables_text: str) -> int:
    """Number of variable keys in a saved_variables.cfg body."""
    return len(re.findall(r"(?m)^[A-Za-z_0-9]+ *=", saved_variables_text))


def last_load_slot(saved_variables_text: str):
    match = re.search(r"(?m)^last_load_slot *= *'([^']+)'", saved_variables_text)
    return match.group(1) if match else None


def detect_mainboard_serial(serial_by_id_lines) -> str | None:
    """First matching mainboard serial from a /dev/serial/by-id listing."""
    lines = [l.strip() for l in serial_by_id_lines if l.strip()]
    for pattern in (MAINBOARD_SERIAL_PATTERN, MAINBOARD_SERIAL_PATTERN_OLD):
        for line in lines:
            if line.startswith(pattern):
                return f"/dev/serial/by-id/{line}"
    return None


def generate_mcu_id_cfg(serial: str) -> str:
    """MCU_ID.cfg content per the factory mcu-id.sh layout."""
    return (f"[mcu]\n"
            f"serial: {serial}\n"
            f"restart_method: command\n")


def convert(modern_printer_data: Path, legacy_config_dir: Path,
            detected_serial: str | None = None) -> dict:
    """Build the migration plan for one printer_data tree.

    The modern tree supplies only the preserved parts (gcodes); config and
    database come from the legacy side. When a detected mainboard serial is
    given, MCU_ID.cfg is generated for the post-flash phase.
    """
    modern_printer_data = Path(modern_printer_data)
    plan = {
        "config": build_legacy_config(legacy_config_dir),
        "mcu_id_generated": None,
        "gcodes_preserved": sorted(
            p.name for p in (modern_printer_data / "gcodes").glob("*")
            if p.is_file()) if (modern_printer_data / "gcodes").is_dir() else [],
        "database": "legacy",
        "region": REGION_POLICY,
        "rules": [
            "config: 1.1.1 package files verbatim (different macro/box loading)",
            "saved_variables: legacy defaults (117 keys; slot-1 vs slot16)",
            "MCU_ID: generated post-flash from detected mainboard serial",
            "gcodes: preserved from the modern tree",
            "moonraker database: legacy state (no schema guarantee)",
        ],
    }
    if detected_serial:
        plan["mcu_id_generated"] = generate_mcu_id_cfg(detected_serial)
    return plan

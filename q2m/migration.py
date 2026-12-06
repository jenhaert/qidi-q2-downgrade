"""Component-wise migration analysis: actual vs. target vs. decision.

Analysis only — nothing here mutates the printer. Every decision cites its
evidence, collected 2026-12-05 read-only: SSH probing of the printer,
string mining of qidiclient, QIDITECH issue #27, the verified 1.1.1
package, the official QIDI wiki and the staged /home/qidi/update state.
"""

from __future__ import annotations

from . import detect

# --- Evidence notes: the source behind every claim used in decisions -------
EVIDENCE = {
    "usb_recognition": (
        "qidiclient ('QD_Max4-client', 90 MB binary) watches exactly two USB "
        "patterns: 'QD_Update/QD_Mandatory_Update.zip' and 'QD_Update/QD_Q2_' "
        "(new-format packages); string mining on the printer, 2026-12-05"),
    "package_format": (
        "new-format packages are firmware_manifest.json-driven with versioned "
        "file names (e.g. QD_Q2_MCU_02.01.01.09_20260303.bin, staged in "
        "/home/qidi/update/ on the printer); the 1.1.1 package contains "
        "neither a manifest nor versioned names (QD_Q2_MCU, QD_Q2_THR, old "
        "SOC deb) — QIDITECH issue #27 root-cause analysis"),
    "version_gate": (
        "the component-selection version comparison counts ANY deviation of "
        "normalized four-part version sequences as 'differing' — without "
        "magnitude comparison, so a lower package version also counts "
        "(decompiled qidiclient, UPDATER-VERGLEICH.md). This still proves "
        "no installable downgrade: the effective blocker is the format "
        "gate — after extraction the client requires /home/qidi/update/"
        "firmware_manifest.json, and no unversioned legacy file substitutes "
        "it; USB scanning needs the 'QD_Q2_' prefix AND a '.zip' ending, "
        "which Q2_V1.1.1.zip (wrong prefix) and the extracted legacy files "
        "(not a zip) both fail"),
    "soc_incomplete": (
        "installing the 1.1.1 SOC deb alone is not a complete downgrade: the "
        "legacy tree deploys through /home/mks (a symlink into /home/qidi) "
        "while the new-generation system structure (qidi-client service "
        "stack, users, boot target) remains — the SOC/MCU divergence class "
        "of issue #27, in reverse"),
    "wlan": (
        "online update downloads from QIDI servers only (download/"
        "online_update.zip observed on the printer, forward-only); the "
        "client self-gates with 'The current client version is too low'"),
    "mcu_flash_mechanics": (
        "board flashing uses the vendor scripts shipped on the printer "
        "(mcu_update.sh, mcu_update_THR.sh, mcu_update_BOX*.sh, hid-flash) "
        "via each MCU's own USB bootloader; the toolhead is UART-attached "
        "(/dev/ttyS4) and is flashed through the mainboard path"),
    "box_compatible": (
        "the box firmware is byte-identical across the 1.1.1 package, the "
        "01.01.02.04 package and the printer staging area (SHA-256 "
        "c09aa5e0a07161f197c597571d96a48ac1cfb3f19a3758576b3428547a424ba9, "
        "verified 2026-12-06 on all three copies plus the printer's "
        "/home/qidi/mcu_box_to_v2_1.1.3.bin) — no flash needed; the printer "
        "already runs it (KLP_MCU_MKS_V2_1.1.3)"),
    "mcu_flash_required": (
        "identify-record comparison (2026-12-06, firmware/mcu-identify-"
        "comparison.json): mainboard KLP_MCU_MAIN_V2_1.0.4 vs 02.01.01.09 "
        "differ in command set (111 vs 103; legacy-only cs1237/hx71x "
        "families, modern-only irq_button/get_boot_reason/"
        "neopixel_breath_cfg) and in the formats of 20+ shared commands; "
        "toolhead KLP_MCU_THR_V2_1.0.5 vs 02.02.01.08 differ in "
        "cs1237_setup_home (modern adds filter=%u — the exact mismatch "
        "documented in issue #27) and in 20+ shared command formats "
        "including config_stepper. The 1.1.1 host cannot drive the modern "
        "MCUs: BOTH mainboard and toolhead must be flashed back"),
    "emergency_path": (
        "proven complete path: KLP_IMG_QD_Q2_V1.0.1 eMMC image (official "
        "Drive folder) followed by the official update chain to 1.1.1 — "
        "requires opening the case (eMMC module + adapter + Etcher or the "
        "QIDI-shipped RKDevTool)"),
    "community_research": (
        "community research 2026-12-06 (13 projects, docs/community-"
        "solutions.md): no documented no-opening downgrade path exists — all "
        "documented routes reflash eMMC via RKDevTool/upgrade_tool with the "
        "1.0.1 factory image (CN UI) and then USB-update to 1.1.1, opening "
        "the case (USB-C behind the left chamber panel); Ultima-Q2 "
        "explicitly confirms 01.01.02+ rejects the 1.1.1 USB package"),
    "ssh_building_blocks": (
        "no-opening building blocks proven by the community: SSH-based deb "
        "installs and service migration (cedbossneo/q2-offload) and SSH-based "
        "MCU flashing via QIDI's own mcu_update.sh plus a Katapult deployer "
        "(n3oney/qidi-q2-klipper path) — see docs/community-solutions.md"),
}

LEGACY_TARGETS = {
    "SOC": {
        "target": ("legacy_mks-Struktur auf Firmware 1.1.1: echtes /home/mks, "
                   "Nutzer mks:netdev, Makerbase-UI-Stack (QD_Q2/Fluidd), "
                   "legacy Dienststruktur"),
        "source": ("Q2_V1.1.1.zip → QD_Q2_SOC deb + legacy Basisstruktur "
                   "(Referenz: 1.0.1-eMMC-Recovery-Abbild)"),
    },
    "mainboard": {
        "target": "KLP_MCU_MAIN_V2_1.0.4",
        "source": ("Q2_V1.1.1.zip → QD_Q2_MCU (46.740 B; Identify-Datensatz "
                   "bei Offset 0x9d8c, SHA-256 eac766ba…90df70)"),
    },
    "toolhead": {
        "target": "KLP_MCU_THR_V2_1.0.5",
        "source": ("Q2_V1.1.1.zip → QD_Q2_THR (34.780 B; Identify-Datensatz "
                   "bei Offset 0x745c, SHA-256 e114de22…c8f8b)"),
    },
    "box": {
        "target": "BOX V2 1.1.3 (KLP_MCU_MKS_V2_1.1.3)",
        "source": "Q2_V1.1.1.zip → mcu_box_to_v2_1.1.3.bin",
    },
}


def _mcu_actual(state: dict, role: str) -> str:
    info = state.get("mcus_vs_baseline", {}).get(role, {})
    det = info.get("detected", {})
    parts = []
    if det.get("usb"):
        parts.append(det["usb"])
    if det.get("klippy_type"):
        parts.append(f"{det['klippy_type']} @ {det.get('klippy_clock_mhz')} MHz")
    expected = info.get("expected", {}).get("fw")
    if expected:
        parts.append(f"(Baseline {expected})")
    return " ".join(parts) if parts else "nicht erkannt"


def build_component_plan(state: dict) -> list:
    """Per component: detected actual state, target with source, decision."""
    rows = []

    actual_soc = (f"Firmware {state.get('firmware')}, Layout {state.get('layout')}, "
                  f"Heimverzeichnis {state.get('home')} "
                  f"(mks→{state.get('mks_symlink')})")
    rows.append({
        "component": "SOC",
        "actual": actual_soc,
        "target": LEGACY_TARGETS["SOC"]["target"],
        "target_source": LEGACY_TARGETS["SOC"]["source"],
        "decision": "GESPERRT — kein gehäuseloser Weg nachgewiesen",
        "reason": ("USB: " + EVIDENCE["usb_recognition"] + " | Format: "
                   + EVIDENCE["package_format"] + " | Versions-Gate: "
                   + EVIDENCE["version_gate"] + " | Unvollständig: "
                   + EVIDENCE["soc_incomplete"]),
    })

    for role, label in (("mainboard", "Mainboard"), ("toolhead", "Toolhead")):
        rows.append({
            "component": label,
            "actual": _mcu_actual(state, role),
            "target": LEGACY_TARGETS[role]["target"],
            "target_source": LEGACY_TARGETS[role]["source"],
            "decision": ("DOWNGRADE-FLASH ERFORDERLICH — belegt durch "
                         "Identify-Dikt-Vergleich; nur im vollständigen SOC-Wechsel"),
            "reason": (EVIDENCE["mcu_flash_required"] + " | "
                       + EVIDENCE["mcu_flash_mechanics"]),
        })

    rows.append({
        "component": "Box",
        "actual": _mcu_actual(state, "box"),
        "target": LEGACY_TARGETS["box"]["target"],
        "target_source": LEGACY_TARGETS["box"]["source"],
        "decision": "ÜBERSPRINGEN — Ziel entspricht dem Iststand",
        "reason": EVIDENCE["box_compatible"],
    })
    return rows


def path_verdict() -> dict:
    """WLAN / regular USB / emergency assessment with evidence."""
    return {
        "wlan": {
            "verdict": "KEIN vollständiger Wechsel möglich",
            "reason": EVIDENCE["wlan"],
        },
        "usb_regular": {
            "verdict": ("KEIN nachgewiesener vollständiger Wechsel: das "
                        "1.1.1-Altformat wird vom 01.01.02.04-Client nicht "
                        "verarbeitet"),
            "reason": (EVIDENCE["usb_recognition"] + " | " + EVIDENCE["package_format"]
                       + " | " + EVIDENCE["version_gate"]),
        },
        "usb_mandatory": {
            "verdict": ("QD_Mandatory_Update.zip erzwingt den vollen Zyklus "
                        "(SOC+MCU+THR+BOX, Issue #27), aber nur für "
                        "Neuformat-Pakete — kein Nachweis für 1.1.1-Inhalte"),
            "reason": EVIDENCE["package_format"],
        },
        "emergency_emmc": {
            "verdict": ("Einziger NACHGEWIESENER vollständiger Weg — "
                        "erfordert Gehäuseöffnung (Notfallverfahren)"),
            "reason": EVIDENCE["emergency_path"],
        },
        "conclusion": ("Ein gehäuseloser vollständiger Wechsel auf legacy_mks "
                       "ist mit WLAN oder dem regulären USB-Port nachweislich "
                       "NICHT möglich (Format-Gate zwingend; der Versions-"
                       "vergleich zählt Abweichungen vierteiliger Versionen in "
                       "beide Richtungen, belegt aber keine Installierbarkeit "
                       "eines Downgrades). 01.01.03.04 ist ausdrücklich KEINE "
                       "Zwischenstufe. Entwicklungsziel ist der direkte "
                       "SSH-Wechsel 01.01.02.04 → 1.1.1 als Einmal-Migrations-"
                       "paket (Auftrags-Verfahren 3): Struktur-Rückstellung mit "
                       "echtem /home/mks und nachweisbarem Systemstart, "
                       "MCU-Rückflash Mainboard→1.0.4 und Toolhead→1.0.5 "
                       "(Identify-Nachweis), Box unverändert. Bis zum Labor-"
                       "nachweis bleibt 'run' gesperrt."),
    }

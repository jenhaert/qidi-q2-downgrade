"""Firmware manifest, official sources and integrity verification.

All entries record origin and verification status. Nothing is flashed by this
module; it only describes, downloads (from official origins) and verifies.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from types import MappingProxyType

# Local firmware store of the research workspace (public vendor files, kept
# outside of git repositories).
FIRMWARE_DIR = Path("~/QIDI-Q2-Research/firmware").expanduser()

MANIFEST = {
    "Q2_V1.1.1.zip": {
        "role": ("full 1.1.1 update package (THR + SOC deb + mainboard MCU "
                 "bin): MCU KLP_MCU_MAIN_V2_1.0.4 (identify @0x9d8c), THR "
                 "KLP_MCU_THR_V2_1.0.5 (identify @0x745c), Box "
                 "KLP_MCU_MKS_V2_1.1.3 (byte-identical with all modern "
                 "packages)"),
        "url": "https://github.com/QIDITECH/QIDI_Q2/releases/download/Q2_V1.1.1/Q2_V1.1.1.zip",
        "size": 137130401,
        "sha256": "4c7d0f5b52d1a780f3e02b92bea6c7b751690c2b4da529eafd2ceb662241ecb7",
        "origin": "QIDITECH/QIDI_Q2 official GitHub release",
        "verification": "downloaded 2026-12-05, SHA-256 matches the official "
                        "GitHub asset digest; local copy in the firmware store; "
                        "region suffix CN/NA absent from file names — verify "
                        "before use",
    },
    "QD_Q2_01.01.02.04.zip": {
        "role": ("current new-UI full package (SOC NA + MCU 02.01.01.09 + "
                 "THR 02.02.01.08 + BOX 02.03.01.13) — reference and "
                 "MCU-identify source, not a plan component"),
        "url": "https://github.com/kokoc26/qidi-q2-fw (release mirror)",
        "size": 242880638,
        "sha256": "92308ee19ddd49b3e8229118a4950d6f0dec993a5e99709e4c88f7e22b89092e",
        "origin": "local copy obtained via the kokoc26/qidi-q2-fw release "
                  "mirror (checksums match the mirror's GitHub release "
                  "assets; no manufacturer signature available)",
        "verification": "SHA-256 matches the mirror release asset "
                       "(UPDATER-VERGLEICH.md); used read-only for static "
                       "comparison",
    },
    "QD_Q2_01.01.03.04.zip": {
        "role": ("newest new-UI full package — reference only, explicitly NOT "
                 "an intermediate step of the migration plan"),
        "url": "https://github.com/kokoc26/qidi-q2-fw (release mirror)",
        "size": 242617367,
        "sha256": "fef2290a30f7d19cb725f182829b05698a7c15c9e08ad0d762ccc69f610507bd",
        "origin": "local copy obtained via the kokoc26/qidi-q2-fw release "
                  "mirror (no manufacturer signature available)",
        "verification": "SHA-256 matches the mirror release asset "
                       "(UPDATER-VERGLEICH.md)",
    },
    "Q2_V1.1.0.zip": {
        "role": "full 1.1.0 update package",
        "url": "https://github.com/QIDITECH/QIDI_Q2/releases/download/Q2_V1.1.0/Q2_V1.1.0.zip",
        "size": 136769734,
        "sha256": None,
        "origin": "QIDITECH/QIDI_Q2 official GitHub release",
        "verification": "size confirmed via GitHub API; asset digest must be "
                        "pulled from the API at download time",
    },
    "KLP_IMG_QD_Q2_V1.0.1_20250505_Release(1).7z": {
        "role": "emergency eMMC recovery image (factory firmware 1.0.0_20250319)",
        "url": "https://drive.google.com/drive/folders/1DSWuDp-SBexRj-f-FzzQahNxTc9IDZGr",
        "size": 1900160385,
        "sha256": "3eb6aa08d55054db19a20ef80d85eaf9297efe307ae5cfa7cc7fba4eb2e366e7",
        "origin": "QIDI official Google-Drive folder, linked from "
                  "wiki.qidi3d.com/en/Memo/flash-emmc; downloaded by the user; "
                  "folder also contains 're-flash emmc English version.docx' "
                  "and RKDevTool_v3.19_for_window.rar",
        "verification": "SHA-256 matches the Google-Drive listing and was "
                        "re-verified locally 2026-12-06; the contained RKFW "
                        "container (RK3308, GPT: uboot/trust/misc/recovery/"
                        "boot/rootfs:grow) was unpacked and its ext4 rootfs "
                        "read via a custom reader — the legacy reference is "
                        "extracted in firmware/extracted/recovery-1.0.1/ "
                        "legacy-reference/ (units, users, sudoers, factory "
                        "baseline); see docs/legacy-reference-1.0.1.md",
    },
    "01.01.02.01 (package)": {
        "role": "new-UI baseline package (reference/comparison only)",
        "url": None,
        "size": None,
        "sha256": None,
        "origin": "not public — QIDI after-sales support (Q2support@qidi3d.com) "
                  "or qidimaker.com download centre",
        "verification": "not obtained",
    },
}

# Independent component pins: derived only after the complete local original
# archive matched MANIFEST's already recorded size and SHA-256. These are not
# hashes of user-selected input files. Keep both levels read-only.
LEGACY_COMPONENTS = MappingProxyType({
    "mainboard": MappingProxyType({
        "archive": "Q2_V1.1.1.zip",
        "archive_sha256": "4c7d0f5b52d1a780f3e02b92bea6c7b751690c2b4da529eafd2ceb662241ecb7",
        "member": "QD_Q2_MCU",
        "size": 46740,
        "sha256": "eac766bab0ba71cff1ec4a09ea51ad4d80bd0f6996466d8818e02412ba90df70",
    }),
    "toolhead": MappingProxyType({
        "archive": "Q2_V1.1.1.zip",
        "archive_sha256": "4c7d0f5b52d1a780f3e02b92bea6c7b751690c2b4da529eafd2ceb662241ecb7",
        "member": "QD_Q2_THR",
        "size": 34780,
        "sha256": "e114de22c629167381b68eb6e477b2a8dc93ee98fb2fbdb3c828f95a224c8f8b",
    }),
})

# Community reference sources named in the development order (to be evaluated
# for procedures, not blindly trusted for binaries).
REFERENCE_SOURCES = {
    "kokoc26/qidi-q2-fw": "https://github.com/kokoc26/qidi-q2-fw "
                          "(extracted firmware tree — useful for cross-version "
                          "file comparison; not an official binary source)",
    "qidi-community/q2-wiki": "https://github.com/qidi-community/q2-wiki",
    "wiki.qidi3d.com flash-emmc": "https://wiki.qidi3d.com/en/Memo/flash-emmc "
                                  "(official emergency eMMC procedure)",
    "Camden-Winder/Qidi-Q2-superuser": "https://github.com/Camden-Winder/Qidi-Q2-superuser",
    "Bunny-Box": "https://github.com/Camden-Winder/Bunny-Box",
}


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_local(name: str, directory: Path = FIRMWARE_DIR) -> dict:
    """Verify a local firmware file against the manifest entry."""
    entry = MANIFEST[name]
    path = directory / name
    result = {"name": name, "exists": path.exists()}
    if not result["exists"]:
        result["status"] = "missing"
        return result
    result["size"] = path.stat().st_size
    if entry.get("size") is not None:
        result["size_ok"] = result["size"] == entry["size"]
    if entry.get("sha256"):
        result["sha256_actual"] = sha256_of(path)
        result["sha256_ok"] = result["sha256_actual"] == entry["sha256"]
        result["status"] = "verified" if result.get("sha256_ok") and result.get("size_ok", True) else "mismatch"
    else:
        result["status"] = "present-unverified (no trusted checksum recorded)"
    return result

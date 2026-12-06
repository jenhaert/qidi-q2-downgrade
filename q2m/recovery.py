"""Read-only documentation and local verification for eMMC recovery.

This module does not access a printer, a USB device, or the network.  It only
describes QIDI's emergency procedure and may hash a recovery archive already
present on the local filesystem.
"""

from __future__ import annotations

import hashlib
from pathlib import Path

from . import firmware


RECOVERY_IMAGE_NAME = next(
    name for name, entry in firmware.MANIFEST.items()
    if entry["role"].startswith("emergency eMMC recovery image")
)
PUBLISHER_CHECKSUM_NOTE = (
    "No official publisher checksum exists; this local SHA-256 cannot verify "
    "publisher authenticity."
)

# Sources are repeated in each item so a printed, individual step remains
# traceable when copied out of the assistant's output.
EMERGENCY_PROCEDURE = [
    "1. Drucker ausschalten und vollständig von der Stromversorgung trennen. "
    "[Quelle: QIDI Wiki, https://wiki.qidi3d.com/en/Memo/flash-emmc]",
    "2. Gehäuse gemäß der offiziellen Re-Flash-Anleitung öffnen und das "
    "eMMC-Modul vorsichtig entnehmen. "
    "[Quelle: QIDI Wiki, https://wiki.qidi3d.com/en/Memo/flash-emmc]",
    "3. Das eMMC-Modul in einen eMMC-Adapter einsetzen und diesen an einen "
    "USB-SD-Kartenleser anschließen. "
    "[Quelle: QIDI Wiki, https://wiki.qidi3d.com/en/Memo/flash-emmc]",
    "4. Das entpackte Image " + RECOVERY_IMAGE_NAME + " mit balenaEtcher "
    "(Version 1.5 oder neuer) oder Rufus auf das eMMC schreiben; alternativ "
    "QIDIs mitgeliefertes RKDevTool verwenden. "
    "[Quelle: QIDI Wiki, https://wiki.qidi3d.com/en/Memo/flash-emmc]",
    "5. eMMC-Modul wieder einsetzen, das Gehäuse wieder zusammenbauen und den "
    "Drucker einschalten. "
    "[Quelle: QIDI Wiki, https://wiki.qidi3d.com/en/Memo/flash-emmc]",
    "6. Danach die offizielle Update-Kette bis Firmware 1.1.1 ausführen: die "
    "aus Q2_V1.1.1.zip entpackten THR-, SOC- und MCU-Dateien auf einen FAT32-"
    "USB-Stick unter QD_Update legen und über den offiziellen Updater "
    "installieren. "
    "[Quelle: docs/update-mechanism-analysis.md, Abschnitt 4]",
    "7. Nach der Wiederherstellung Auto Bed Leveling und Input Shaping neu "
    "kalibrieren. "
    "[Quelle: docs/update-mechanism-analysis.md, Abschnitt 4; QIDI Wiki, "
    "https://wiki.qidi3d.com/en/Memo/flash-emmc]",
]


def _sha256_of(path: Path) -> str:
    """Return a SHA-256 digest while reading the file in bounded chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_local_image(directory=None) -> dict:
    """Describe and hash the local emergency image without changing any state."""
    base_directory = firmware.FIRMWARE_DIR if directory is None else Path(directory)
    path = base_directory / RECOVERY_IMAGE_NAME
    result = {
        "name": RECOVERY_IMAGE_NAME,
        "exists": path.exists(),
        "status": "unverified-against-publisher",
        "note": PUBLISHER_CHECKSUM_NOTE,
    }
    if not result["exists"]:
        result["status"] = "missing"
        return result

    result["size"] = path.stat().st_size
    result["sha256"] = _sha256_of(path)
    return result


def render_procedure() -> list[str]:
    """Return a copy of the numbered, cited emergency procedure."""
    return list(EMERGENCY_PROCEDURE)

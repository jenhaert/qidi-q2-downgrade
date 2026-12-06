"""Read-only hardware and firmware detection for the QIDI Q2 over SSH.

Every command issued to the printer is constructed in this module and checked
against a deny-list first; the printer is never modified. The known-good MCU
baselines below are expectations, not detected firmware. USB product names
provide mainboard/box versions; klippy.log provides type/clock evidence only.
The UART toolhead firmware remains UNKNOWN without a real Identify source.
"""

from __future__ import annotations

import re
import subprocess
from .ssh_transport import destination, socket_only_argv, validate_socket

DEFAULT_HOST = "mks@192.168.1.50"
DEFAULT_SOCKET = "~/.ssh/qidi-q2-research.sock"

# Defense in depth: commands are built only from this module, but nothing
# matching a mutating pattern may ever reach the printer.
_FORBIDDEN = (
    "rm ", "mv ", "cp ", "ln ", "tee", ">>", "> ", "touch", "mkdir", "rmdir",
    "apt", "dpkg", "reboot", "shutdown", "poweroff", "systemctl start",
    "systemctl stop", "systemctl enable", "systemctl disable",
    "systemctl mask", "systemctl unmask", "hid-flash", "dd ", "mount",
    "umount", "mkfs", "chown", "chmod", "sed -i", "echo ", "printf ",
    "python", "perl", "bash ", "sh ", "curl", "wget", "scp", "rsync",
    "install ", "useradd", "groupadd", "passwd", "kill", "pkill", "nohup",
)

# Known baseline of the user's printer (from the development order; to be
# re-verified by every probe before any migration is ever planned).
# usb_version: the version encoded in the USB product name, where applicable.
KNOWN_MCUS = {
    "mainboard": {"mcu": "stm32f407xx", "clock_mhz": 168,
                  "expected_fw": "02.01.01.09", "usb_version": "1.0.9"},
    "toolhead": {"mcu": "stm32f103xe", "clock_mhz": 72,
                 "expected_fw": "02.02.01.08", "usb_version": None},
    "box": {"mcu": "stm32f401xc", "clock_mhz": 84,
            "expected_fw": "KLP_MCU_MKS_V2_1.1.3", "usb_version": "1.1.3"},
}

# klippy.log MCU names for each role (for type/clock verification).
KLIPPY_MCU_NAMES = {"mainboard": "mcu", "toolhead": "THR", "box": "mcu_box1"}


class SafetyError(RuntimeError):
    """A command was rejected because it is not provably read-only."""


def guard(command: str) -> None:
    lowered = command.lower()
    for bad in _FORBIDDEN:
        if bad in lowered:
            raise SafetyError(f"refusing non-read-only command: {command!r}")


class SshProbe:
    """Runs guarded read-only commands via the existing SSH control master."""

    def __init__(self, host: str = DEFAULT_HOST, socket_path: str = DEFAULT_SOCKET):
        self.host = destination(host)[0]
        self.socket = validate_socket(socket_path)

    def _base_argv(self) -> list[str]:
        return (["ssh", "-o", "BatchMode=yes"] + socket_only_argv(self.socket)
                + [destination(self.host)[0]])

    def master_running(self) -> bool:
        result = subprocess.run(
            self._base_argv()[:-1] + ["-O", "check", self.host],
            capture_output=True, text=True, timeout=15)
        return result.returncode == 0 and "Master running" in (result.stdout + result.stderr)

    def try_run(self, command: str, timeout: int = 25):
        guard(command)
        result = subprocess.run(
            self._base_argv() + [command],
            capture_output=True, text=True, timeout=timeout)
        return result.returncode, result.stdout, result.stderr

    def run(self, command: str, timeout: int = 25) -> str:
        rc, out, err = self.try_run(command, timeout)
        if rc != 0:
            raise RuntimeError(
                f"command failed ({rc}): {command!r}: {err.strip()[:200]}")
        return out


def parse_iso_version(text: str):
    """Newest QD_Q2 firmware entry of an iso_version.txt dump, or None."""
    found = re.findall(r"Add (QD_Q2_[0-9.]+)", text)
    if not found:
        return None
    return found[-1].removeprefix("QD_Q2_")


def parse_serial_devices(text: str) -> list:
    """Parse /dev/serial/by-id listing into name/version dictionaries."""
    devices = []
    for line in text.splitlines():
        line = line.strip()
        m = re.match(
            r"usb-Klipper_(?P<name>.+?)_(?P<ver>\d+\.\d+\.\d+)_[0-9A-Fa-f]+-if00$",
            line)
        if m:
            devices.append({"usb_name": m.group("name"),
                            "version": m.group("ver"), "raw": line})
    return devices


def parse_os_release(text: str) -> dict:
    info = {}
    for line in text.splitlines():
        if "=" in line and not line.strip().startswith("#"):
            key, value = line.split("=", 1)
            info[key.strip()] = value.strip().strip('"')
    return info


def parse_klippy_mcu_config(text: str) -> dict:
    """Parse 'MCU '<name>' config: ... MCU=<type> ... CLOCK_FREQ=<hz>' lines."""
    result = {}
    for match in re.finditer(r"MCU '([^']+)' config:(.*)", text or ""):
        name, line = match.group(1), match.group(2)
        mcu = re.search(r"MCU=(\S+)", line)
        clock = re.search(r"CLOCK_FREQ=(\d+)", line)
        result[name] = {"mcu": mcu.group(1) if mcu else None,
                       "clock_mhz": int(clock.group(1)) // 1_000_000 if clock else None}
    return result


# Legacy targets are the Identify versions from the pinned 1.1.1 references.
LEGACY_MCUS = {
    role: {**spec, **({"expected_fw": "KLP_MCU_MAIN_V2_1.0.4", "usb_version": "1.0.4"}
                    if role == "mainboard" else
                    {"expected_fw": "KLP_MCU_THR_V2_1.0.5"} if role == "toolhead" else {})}
    for role, spec in KNOWN_MCUS.items()
}


def summarize_mcus(devices: list, klippy_config: str, layout: str = "q2_112") -> dict:
    """Compare observations to layout-specific expectations, never infer UART FW."""
    types = parse_klippy_mcu_config(klippy_config)
    baseline = {"q2_112": KNOWN_MCUS, "legacy_mks": LEGACY_MCUS}.get(layout)
    report = {}
    for role, hardware in KNOWN_MCUS.items():
        spec = baseline[role] if baseline else None
        matches = [d for d in devices if
                   (role == "mainboard" and d["usb_name"].upper().startswith("QIDI_MAIN_V2"))
                   or (role == "box" and "BOX" in d["usb_name"].upper())]
        # Ambiguous USB enumeration must not choose an arbitrary passing device.
        usb = matches[0] if len(matches) == 1 else None
        info = types.get(KLIPPY_MCU_NAMES[role])
        type_ok = bool(info and info.get("mcu") == hardware["mcu"]
                       and info.get("clock_mhz") == hardware["clock_mhz"])
        usb_ok = (usb["version"] == spec["usb_version"]
                  if usb is not None and spec and spec["usb_version"] else None)
        status = "UNKNOWN" if usb_ok is None else "MATCH" if usb_ok else "MISMATCH"
        report[role] = {
            "expected": {"mcu": hardware["mcu"], "clock_mhz": hardware["clock_mhz"],
                         "fw": spec["expected_fw"] if spec else None},
            "detected": {"usb": f"{usb['usb_name']} {usb['version']}" if usb else None,
                         "klippy_type": info and info.get("mcu"),
                         "klippy_clock_mhz": info and info.get("clock_mhz"),
                         "firmware_version": usb["version"] if usb else None,
                         "firmware_source": "usb-product-name" if usb else None},
            "baseline_layout": layout if baseline else None,
            "type_matches_baseline": type_ok,
            "usb_version_matches_baseline": usb_ok,
            "firmware_status": status,
            "overall_ok": bool(baseline and type_ok and usb_ok is True),
            "note": ("UART-attached: firmware UNKNOWN; klippy type/clock and the "
                     "expected baseline are not firmware evidence. A real Identify "
                     "version source is required." if role == "toolhead" else
                     "Layout baseline UNKNOWN" if baseline is None else
                     "USB missing or ambiguous" if usb is None else None),
        }
    return report


def detect_layout(ssh) -> dict:
    """Inspect structure before reading any home-specific file."""
    rc, link, _ = ssh.try_run("readlink /home/mks")
    link = link.strip() if rc == 0 else None
    outcomes = {}
    for key, command in {
        "mks_link": "test -L /home/mks",
        "mks_real": "test -d /home/mks && ! test -L /home/mks",
        "qidi_real": "test -d /home/qidi && ! test -L /home/qidi",
        "mks_exists": "test -e /home/mks -o -L /home/mks",
        "qidi_exists": "test -e /home/qidi -o -L /home/qidi",
        "sandbox": "test -e /root/q2_migration_backup -o -L /root/q2_migration_backup",
    }.items():
        code, _, _ = ssh.try_run(command)
        outcomes[key] = code == 0 if code in (0, 1) else None
    # test -e returns 1 for BOTH absence and inaccessible parents. The mks
    # privilege model is unqualified; do not turn hidden /root backups into
    # a fabricated clean legacy baseline, and do not improvise sudo.
    if outcomes["sandbox"] is False:
        code, _, _ = ssh.try_run("test -x /root")
        if code != 0:
            outcomes["sandbox"] = None
    home = None
    if None in outcomes.values():
        layout = "unknown"
    elif outcomes["sandbox"]:
        layout = "in_progress"
    elif (outcomes["mks_link"] and link in ("/home/qidi", "qidi")
          and outcomes["qidi_real"]):
        layout, home = "q2_112", "/home/qidi"
    elif outcomes["mks_real"] and not outcomes["qidi_exists"]:
        layout, home = "legacy_mks", "/home/mks"
    elif any(outcomes.values()) or link:
        layout = "mixed"
    else:
        layout = "unknown"
    source = f"{home}/iso_version.txt" if home else None
    if layout == "in_progress":
        code, _, _ = ssh.try_run("test -d /root/q2_migration_backup/qidi && ! test -L /root/q2_migration_backup/qidi")
        if code == 0:
            source = "/root/q2_migration_backup/qidi/iso_version.txt"
    return {"layout": layout, "home": home, "mks_symlink": link,
            "layout_evidence": outcomes, "iso_source": source}


def probe(host: str = DEFAULT_HOST, socket_path: str = DEFAULT_SOCKET) -> dict:
    """Collect the full read-only printer state. Raises if master is down."""
    ssh = SshProbe(host, socket_path)
    if not ssh.master_running():
        raise RuntimeError(
            "SSH control master is not running; open an authenticated master "
            "first (the assistant never creates connections or handles secrets)")

    state: dict = {"host": host, "mode": "read-only-probe", **detect_layout(ssh)}
    home = state["home"]
    rc, iso, _ = (ssh.try_run(f"tail -8 {state['iso_source']}")
                  if state["iso_source"] else (1, "", ""))
    version = parse_iso_version(iso) if rc == 0 else None
    state["iso_version_tail"] = [line for line in iso.splitlines() if line.strip()][-6:]
    state["iso_status"] = ("snapshot" if version and state["layout"] == "in_progress"
                           else "available" if version else "unknown")
    state["firmware"] = version if home else None
    state["os"] = parse_os_release(ssh.run("cat /etc/os-release"))
    state["arch"] = ssh.run("uname -m").strip()
    rc, usb, _ = ssh.try_run("ls /dev/serial/by-id/")
    state["serial_devices"] = parse_serial_devices(usb) if rc == 0 else []
    state["serial_devices_status"] = "available" if rc == 0 else "unknown"

    klippy_cfg = ""
    for mcu_name in (KLIPPY_MCU_NAMES.values() if home else ()):
        rc, out, _ = ssh.try_run(
            f'grep -h -m1 "MCU \'{mcu_name}\' config" {home}/printer_data/logs/klippy.log')
        if rc == 0:
            klippy_cfg += out
    state["klippy_mcu_config_raw"] = klippy_cfg.strip() or None
    state["mcus_vs_baseline"] = summarize_mcus(state["serial_devices"], klippy_cfg, state["layout"])

    rc, cfg, _ = (ssh.try_run(f"cat {home}/printer_data/config/MCU_ID.cfg")
                  if home else (1, "", ""))
    state["mcu_id_cfg"] = cfg.strip() if rc == 0 and cfg.strip() else None

    rc, thr, _ = (ssh.try_run(f"grep -A3 'mcu THR' {home}/printer_data/config/printer.cfg")
                  if home else (1, "", ""))
    state["thr_section"] = thr.strip() if rc == 0 and thr.strip() else None
    serial = re.search(r"serial:\s*(\S+)", state["thr_section"] or "")
    state["thr_serial"] = serial.group(1) if serial else None

    services = ssh.run(
        "systemctl list-units --type=service --state=running --no-legend --no-pager")
    wanted = ("klipper", "moonraker", "qidi", "makerbase", "qidilink",
              "algo", "helix", "nginx", "ustreamer", "webhook")
    state["running_services"] = [line.split()[0] for line in services.splitlines()
                                 if line.strip()
                                 and any(w in line.lower() for w in wanted)]

    rc, df, _ = ssh.try_run(f"df -Pk {home}") if home else (1, "", "")
    try:
        state["disk_free_kb"] = int(df.splitlines()[-1].split()[3])
    except (ValueError, IndexError):
        state["disk_free_kb"] = None

    rc, home_list, _ = ssh.try_run(f"ls {home}") if home else (1, "", "")
    mods = {
        "happy_hare": "Happy-Hare" in home_list,
        "helixscreen": "helixscreen" in home_list.lower(),
        "fluidd": "fluidd" in home_list.lower(),
        "legacy_qd_ui": "QD_Q2" in home_list,
        "qidi_client": "QIDI_Client" in home_list,
    }
    rc, _, _ = ssh.try_run(f"ls {home}/printer_data/config/mmu") if home else (1, "", "")
    mods["mmu_config_present"] = rc == 0
    rc, _, _ = ssh.try_run(f"ls {home}/aio_config_backup") if home else (1, "", "")
    mods["aio_snapshot_present"] = rc == 0
    state["modifications"] = mods
    return state

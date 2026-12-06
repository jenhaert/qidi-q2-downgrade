"""Plan and verify the unmodified Qidi Q2 Superuser installation.

This module deliberately never executes the upstream installer.  It records
the audited automation surface of ``Q2/aio_menu.sh`` at
Camden-Winder/Qidi-Q2-superuser ``b7d88e7`` (AIO RC3.04), builds a human or
driver-facing plan, and performs filesystem-oriented post-install checks.
Repository tests must not execute the installer, contact a printer, or use
the network.
"""

from __future__ import annotations

import os
from typing import Any

from .verified_installer import prepare_bunnybox, prepare_session


# Re-audit aio_menu.sh, the remotely fetched BunnyBox/HelixScreen scripts, and
# the interaction plan before changing this pin.  A short hash is intentional:
# it is the upstream pin supplied by the migration project and Git resolves it
# to b7d88e7a009caa60260a141149571d8f744480e9.
PINNED_REVISION = "b7d88e7"
UPSTREAM_REPOSITORY = "Camden-Winder/Qidi-Q2-superuser"
AIO_VERSION = "RC3.04"
AIO_MENU_PATH = "Q2/aio_menu.sh"

# The installer URL the pinned AIO executes (aio_menu.sh line 87). It is a
# MOVING reference: raw.githubusercontent.com …/refs/heads/main/… resolves
# to whatever the Bunny-Box repository's main branch holds at fetch time.
# The Bunny-Box repository has no version marker of its own (no AIO_VERSION
# equivalent), so the identity of what actually runs is the FILE HASH.
BUNNYBOX_INSTALLER_URL = (
    "https://raw.githubusercontent.com/Camden-Winder/Bunny-Box/"
    "refs/heads/main/Q2/install-bb-q2.sh"
)

# Locally audited Bunny-Box installer stands (sha256 of install-bb-q2.sh).
# The migration only proceeds when the fetched installer matches one of
# these hashes; anything else is "unaudited" and requires a fresh audit
# BEFORE the first execution on the printer.
AUDITED_BUNNYBOX = {
    # Camden-Winder/Bunny-Box local clone, branch q2-112-cold-profile
    # (ceb4444, based on the PR #11 merge 9a541bb) — reviewed 2026-12-06
    "b8774e8955521bd2efbd93140c174c9b7e9c3fc077b241b3eedf522b9c666d07":
        "Camden-Winder/Bunny-Box q2-112-cold-profile @ ceb4444 "
        "(PR-#11-Basis 9a541bb), lokal geprüft 2026-12-06",
}


def snapshot_installer(url: str, *, timeout: int = 30) -> dict:
    """Fetch an installer URL and identify what would actually run.

    Downloads via curl (the same fetch primitive the AIO uses; file:// URLs
    work and keep tests network-free), computes the sha256 and classifies
    the stand against AUDITED_BUNNYBOX. Must be called BEFORE the installer
    executes so the version question ("main is moving") is answered with a
    recorded hash, not trust.
    """
    import hashlib
    import subprocess
    result = subprocess.run(["curl", "-fsSL", url], capture_output=True,
                            timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(
            f"installer fetch failed ({result.returncode}): {url}")
    data = result.stdout
    digest = hashlib.sha256(data).hexdigest()
    known = AUDITED_BUNNYBOX.get(digest)
    return {
        "url": url,
        "sha256": digest,
        "bytes": len(data),
        "status": "audited" if known else "unaudited",
        "audited_as": known,
    }


# Line numbers refer to upstream/main at PINNED_REVISION.  These facts are
# constants rather than executable automation because only the original
# installer may mutate a printer after the migration approval gate.
INSTALLER_ANALYSIS = {
    "source": f"{UPSTREAM_REPOSITORY}@{PINNED_REVISION}:{AIO_MENU_PATH}",
    "main_menu": {
        "function": "main_loop",
        "lines": "5963-6037",
        "detail": (
            "draw_menu(), read -r choice </dev/tty (line 5967), then a case "
            "dispatch; option 1 calls install_bunnybox_helixscreen (5969)."
        ),
    },
    "option_1": {
        "function": "install_bunnybox_helixscreen",
        "lines": "5531, 5333-5529",
        "detail": (
            "The wrapper delegates to _install_bunnybox. That runs preflight, "
            "takes an AIO snapshot, invokes BunnyBox, installs HelixScreen, "
            "writes unified configs/KAMP, then verifies runtime health."
        ),
    },
    "layout": {
        "function": "detect_q2_firmware_layout / require_supported_firmware_layout",
        "lines": "25-82, 219-238, 1690-1694",
        "detail": (
            "legacy_mks is accepted only when /home/mks/printer_data/config "
            "exists and no q2_112 discriminator matched. q2_112 matches a "
            "/home/mks -> /home/qidi target, /home/qidi/QIDI_Client, or a "
            "qidi-client.service unit and has mutation disabled. legacy_mks "
            "uses mks, /home/mks, makerbase-client, LightDM, and ustreamer."
        ),
    },
    "preflight": {
        "function": "preflight / _preflight_common",
        "lines": "1660-1694",
        "detail": (
            "Requires supported mutation layout, a successful HEAD request to "
            "raw.githubusercontent.com, and /home/mks/printer_data/config. "
            "It only warns when printer.cfg lacks enable_force_move.*True."
        ),
    },
    "prompts": (
        {
            "name": "disclaimer",
            "function": "show_disclaimer -> confirm",
            "lines": "5848-5886",
            "answer": "yes",
            "condition": "always before main_loop",
        },
        {
            "name": "main menu option",
            "function": "main_loop",
            "lines": "5963-5969",
            "answer": "1",
            "condition": "always",
        },
        {
            "name": "existing Happy Hare action",
            "function": "_install_bunnybox",
            "lines": "5345-5369",
            "answer": "1 (upgrade) or 2 (fresh), selected only after an explicit state decision",
            "condition": "only when mmu/mmu_parameters.cfg already exists",
        },
        {
            "name": "remove stale artifacts",
            "function": "_install_bunnybox -> confirm",
            "lines": "5370-5384; confirm 5848-5857",
            "answer": "yes only if stale artifacts were audited as safe to remove",
            "condition": "only for partial/stale BunnyBox artifacts",
        },
        {
            "name": "BunnyBox sub-installer prompts",
            "function": "run_remote_script($BUNNYBOX_INSTALLER)",
            "lines": "87, 1476-1486, 5389-5405",
            "answer": "not pre-answerable from this pin; inspect/pin the downloaded script first",
            "condition": "always during remote BunnyBox installation",
        },
        {
            "name": "HelixScreen startup wizard acknowledgement",
            "function": "_install_bunnybox",
            "lines": "5441-5462",
            "answer": "yes, but only after completing the physical screen wizard",
            "condition": "after HelixScreen install",
        },
        {
            "name": "process optimization",
            "function": "_install_bunnybox -> offer_process_optimization",
            "lines": "5491, 1877-1977; confirm 5848-5857",
            "answer": "no unless the listed service disables/masks were reviewed",
            "condition": "always after the installation checks; declining is non-fatal",
        },
        {
            "name": "return-to-menu pauses",
            "function": "press_enter",
            "lines": "1470-1474; called after failures and at 5528",
            "answer": "Enter",
            "condition": "post-install or error paths",
        },
    ),
    "tty": {
        "detail": (
            "The main selection, confirm(), press_enter(), existing-Happy-Hare "
            "choice, and wizard acknowledgement all use </dev/tty. stdin "
            "piping cannot complete option 1; a controlling terminal is needed."
        ),
        "lines": "1470-1474, 5355, 5445-5462, 5848-5857, 5963-5969",
    },
    "remote_bunnybox": {
        "function": "run_remote_script / _install_bunnybox",
        "lines": "87, 1476-1486, 5389-5410",
        "detail": (
            "BUNNYBOX_INSTALLER is a moving raw GitHub main URL. The AIO fetches "
            "it to mktemp, chmods it, and executes it unmodified. Its prompt "
            "surface is outside the AIO pin and must be audited separately."
        ),
    },
    "revert": {
        "function": "main_loop option 5 / revert_to_backup",
        "lines": "5991-6005, 4326-4409",
        "detail": (
            "Option 5 is guarded by legacy layout, confirms full revert, "
            "requires a non-empty aio_config_backup snapshot, uninstalls AIO "
            "components, and rsync --delete restores the saved config."
        ),
    },
}


AUTOMATION_STRATEGIES = (
    {
        "name": "stdin pipe",
        "works_for_this_installer": False,
        "lab_verifiable": True,
        "trade_off": (
            "Useful only to demonstrate failure: option 1 reads /dev/tty, so "
            "echo/printf piping cannot supply the required answers."
        ),
    },
    {
        "name": "PTY expect-style driver",
        "works_for_this_installer": True,
        "lab_verifiable": True,
        "trade_off": (
            "A pseudo-terminal can answer audited AIO prompts, match output, "
            "and stop at the unpinned BunnyBox boundary; physical screen work "
            "and real services still require a printer."
        ),
    },
    {
        "name": "tmux send-keys",
        "works_for_this_installer": True,
        "lab_verifiable": True,
        "trade_off": (
            "Drives the controlling TTY without modifying upstream, but timing "
            "and output matching are weaker than a PTY driver; keep a human at "
            "the BunnyBox and HelixScreen wizard boundaries."
        ),
    },
)


def build_plan() -> list[dict[str, Any]]:
    """Return the ordered, non-executing superuser-phase plan.

    The caller must execute the original installer separately after the
    migration approval gate has accepted firmware 1.1.1 legacy_mks.
    """
    return [
        {
            "id": "pin-verification",
            "action": "Fetch aio_menu.sh exactly at the pinned Git revision and record SHA-256.",
            "revision": PINNED_REVISION,
            "path": AIO_MENU_PATH,
        },
        {
            "id": "legacy-preflight",
            "action": (
                "Expect healthy 1.1.1 legacy_mks: real /home/mks with "
                "printer_data/config, no q2_112 discriminator, mks home, "
                "makerbase-client and LightDM legacy display stack; confirm "
                "Klipper/Moonraker service health before continuing."
            ),
        },
        {
            "id": "option-1",
            "action": "Launch the unmodified AIO in a controlling TTY; accept disclaimer and select option 1.",
            "answers": ("yes", "1"),
        },
        {
            "id": "prompt-boundaries",
            "action": (
                "Answer only audited conditional prompts: choose existing-Happy-Hare "
                "upgrade/fresh policy, approve stale cleanup only after review, "
                "audit the runtime-downloaded BunnyBox installer, and acknowledge "
                "the HelixScreen wizard only after it completes on the printer."
            ),
            "prompts": INSTALLER_ANALYSIS["prompts"],
        },
        {
            "id": "post-install-verification",
            "action": (
                "Verify BunnyBox/Happy Hare markers, HelixScreen settings and "
                "service, MMU configuration, AIO marker/configs, and the "
                "aio_config_backup snapshot; then perform the installer-requested "
                "Klipper firmware restart and health check."
            ),
        },
        {
            "id": "revert-path",
            "action": (
                "If recovery is needed, use AIO option 5 on legacy_mks, confirm "
                "the revert, and restore from /home/mks/aio_config_backup; it "
                "requires a non-empty snapshot."
            ),
        },
    ]


def _exists(state: Any, path: str) -> bool:
    """Read an existence predicate from a host-like object or simple state."""
    exists = getattr(state, "exists", None)
    if callable(exists):
        return bool(exists(path))
    if isinstance(state, dict):
        entries = state.get("exists", state.get("paths", ()))
        if isinstance(entries, dict):
            return bool(entries.get(path))
        return path in entries
    return False


def _read_file(state: Any, path: str) -> str:
    """Read text from the supplied read-only host abstraction, if available."""
    reader = getattr(state, "read_file", None)
    if callable(reader):
        try:
            return str(reader(path))
        except (FileNotFoundError, KeyError):
            return ""
    if isinstance(state, dict):
        return str(state.get("files", {}).get(path, ""))
    return ""


def verify_installation(state: Any, *, strict=False) -> list[dict[str, Any]]:
    """Check expected markers through a read-only host-like object.

    ``state`` may expose ``exists(path)`` and ``read_file(path)`` or be a dict
    with ``paths``/``exists`` and ``files``. Results are diagnostic; this
    function neither runs services nor changes a printer.
    """
    if strict:
        return _verify_acceptance_files(state)
    home = "/home/mks"
    config = f"{home}/printer_data/config"
    mmu_root = f"{config}/mmu"
    checks = [
        ("aio snapshot", f"{home}/aio_config_backup", "exists"),
        ("AIO marker", f"{config}/aoi.ini", "exists"),
        ("Happy Hare source", f"{home}/Happy-Hare", "exists"),
        ("MMU parameters", f"{mmu_root}/mmu_parameters.cfg", "exists"),
        ("HelixScreen settings", f"{home}/helixscreen/config/settings.json", "exists"),
        ("BunnyBox printer config", f"{config}/printer.cfg", "bunnybox-config"),
        ("BunnyBox macro config", f"{config}/gcode_macro.cfg", "exists"),
    ]
    results = []
    for name, path, kind in checks:
        ok = _exists(state, path)
        if kind == "bunnybox-config" and ok:
            contents = _read_file(state, path)
            # The AIO's own verifier requires the file; this additional marker
            # catches the stale active stock box include that its lines 617-628
            # identify as incompatible with Happy Hare.
            ok = "[include box.cfg]" not in contents
        results.append({"name": name, "path": path, "ok": ok})
    return results


class InstallerPtyDriver:
    """Laboratory dialogue parser, NOT qualified installer automation.

    Only inert, explicitly selected lab commands may use this helper. The
    production entry point remains closed: neither a generic command nor a
    matched banner establishes installer identity or installation success.
    Handoff means stop and reap the lab process, not a live resumable session.
    """

    DISCLAIMER_PROMPT = r"(?m)^I understand and wish to continue \[y/N\]:[ \t]*"
    MENU_PROMPT = (
        r"(?m)^Qidi Q2 Superuser - AIO Setup Menu[^\r\n]*\r?\n"
        r".*?^[ \t]*1\) Install BunnyBox & HelixScreen[^\r\n]*\r?\n"
        r".*?^Enter selection:[ \t]*"
    )
    # Detection only: no post-selection prompt is ever automatically answered.
    DIALOG_PROMPT = r"(?m)^[^\r\n]*[?:][ \t]*(?:\([yYnN]/[yYnN]\)[ \t]*)?"

    def __init__(self, command, timeout: float = 30.0, env=None):
        import math
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        self.command = [str(part) for part in command]
        self.timeout = timeout
        self.env = env
        self.transcript: list[tuple] = []
        self.buffer = b""
        self.master = None
        self.process = None

    def start(self) -> None:
        import fcntl
        import pty
        import subprocess
        import termios
        if self.process is not None or self.master is not None:
            raise RuntimeError("driver sessions are single-use")
        master, slave = pty.openpty()
        try:
            # setsid alone does not acquire a controlling tty. Popen performs
            # it before this lab-only preexec hook (do not use in threaded apps).
            self.process = subprocess.Popen(
                self.command, stdin=slave, stdout=slave, stderr=slave,
                start_new_session=True, env=self.env,
                preexec_fn=lambda: fcntl.ioctl(slave, termios.TIOCSCTTY, 0))
            self.master = master
        except BaseException:
            os.close(master)
            raise
        finally:
            os.close(slave)

    def _read(self, deadline: float) -> None:
        import errno
        import re
        import select
        import time
        if self.master is None:
            raise RuntimeError("driver not started or already closed")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("lab dialogue deadline exceeded")
        ready, _, _ = select.select([self.master], [], [], min(0.05, remaining))
        if not ready:
            return
        try:
            chunk = os.read(self.master, 4096)
        except OSError as error:
            if error.errno == errno.EIO:
                raise EOFError("lab tty closed") from error
            raise
        if not chunk:
            raise EOFError("lab tty closed")
        self.transcript.append(("recv", chunk))
        # Keep raw evidence; remove ANSI CSI noise only from matching state.
        self.buffer = re.sub(rb"\x1b\[[0-?]*[ -/]*[@-~]", b"", self.buffer + chunk)
        if len(self.buffer) > 1024 * 1024:
            raise RuntimeError("unmatched lab output limit exceeded")

    def expect(self, pattern: str, timeout: float | None = None):
        """Bounded match against ANSI-normalized output, consuming one event."""
        import re
        import time
        if self.master is None or self.process is None:
            raise RuntimeError("driver not started")
        compiled = re.compile(pattern.encode("utf-8"), re.DOTALL)
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        while True:
            match = compiled.search(self.buffer)
            if match:
                consumed, self.buffer = self.buffer[:match.end()], self.buffer[match.end():]
                return consumed.decode("utf-8", "replace")
            self._read(deadline)

    def send(self, text: str) -> None:
        if self.master is None:
            raise RuntimeError("driver not started")
        payload = text.encode("utf-8")
        if os.write(self.master, payload) != len(payload):
            raise RuntimeError("short lab tty write")
        self.transcript.append(("send", payload))

    def sendline(self, text: str) -> None:
        self.send(text + "\n")

    def close(self) -> None:
        """Terminate the entire owned session, escalate, reap, close the PTY.

        Signal the group even if its leader already exited: descendants can
        retain the terminal or ignore TERM. Every wait has a fixed bound.
        """
        import signal
        import subprocess
        import time
        if self.master is None:
            return
        try:
            if self.process is not None:
                pgid = self.process.pid
                def signal_group(sig):
                    try:
                        os.killpg(pgid, sig)
                    except ProcessLookupError:
                        pass
                signal_group(signal.SIGTERM)
                try:
                    self.process.wait(timeout=0.15)
                except subprocess.TimeoutExpired:
                    pass
                # Allow a short graceful interval for descendants as well.
                deadline = time.monotonic() + 0.02
                while time.monotonic() < deadline:
                    time.sleep(0.005)
                signal_group(signal.SIGKILL)
                self.process.wait(timeout=0.2)
        finally:
            if self.master is not None:
                master, self.master = self.master, None
                os.close(master)

    def wait(self, timeout: float | None = None) -> int:
        """Bounded drain; always clean up, and never turn timeout into success."""
        import time
        if self.master is None or self.process is None:
            raise RuntimeError("driver not started")
        deadline = time.monotonic() + (self.timeout if timeout is None else timeout)
        try:
            while True:
                try:
                    self._read(deadline)
                    self.buffer = b""
                except EOFError:
                    return self.process.wait(timeout=max(0.001, deadline - time.monotonic()))
        finally:
            self.close()

    def drive_option_1(self, **kwargs) -> dict:
        """Closed production surface; lab parsing is not installer approval."""
        raise RuntimeError("installer gate CLOSED; use drive_lab_option_1 only for inert fixtures")

    def drive_lab_option_1(self) -> dict:
        """Answer the exact disclaimer, then menu 1; hand off every next prompt.

        No installer is authorized by this method. No final goal is checked,
        so even a clean exit or returned menu is explicitly incomplete.
        """
        import re
        result = {"status": "error", "boundary": None, "stage": "start",
                  "failure": None, "complete": False, "exit_code": None}
        try:
            self.start()
            result['stage'] = 'disclaimer'
            self.expect(self.DISCLAIMER_PROMPT)
            self.sendline('y')
            result['stage'] = 'menu'
            self.expect(self.MENU_PROMPT)
            self.sendline('1')
            result['stage'] = 'option-1'
            dialogue = self.expect(self.DIALOG_PROMPT)
            if re.search(self.MENU_PROMPT, dialogue, re.DOTALL):
                result['status'] = 'menu-returned'
            else:
                # Classify the actual prompt line, not arbitrary earlier
                # BunnyBox/Happy Hare banners. Unknowns also stop unanswered.
                prompt = dialogue.strip().splitlines()[-1].lower()
                boundary = 'unknown-dialog'
                for pattern, name in (
                    (r'helixscreen|wizard', 'helixscreen-wizard'),
                    (r'happy hare.*(?:upgrade|fresh)|(?:upgrade|fresh).*happy hare', 'happy-hare-policy'),
                    (r'(?:remove|clean).*stale|stale.*(?:remove|clean)', 'stale-cleanup'),
                    (r'serial', 'serial-selection'),
                    (r'config', 'configuration'),
                    (r'sensor', 'sensor-selection'),
                ):
                    if re.search(pattern, prompt):
                        boundary = name
                        break
                if (prompt.startswith('do you want to continue?') and
                        'Installing BunnyBox (Happy Hare MMU)' in dialogue):
                    boundary = 'bunnybox-dialog'
                result.update(status='handoff', boundary=boundary)
        except TimeoutError as error:
            result.update(status='timeout', failure=str(error))
        except EOFError as error:
            result.update(status='incomplete', failure=str(error))
        except Exception as error:
            result.update(status='error', failure=f'{type(error).__name__}: {error}')
        finally:
            # Preserve natural exit separately from termination at a boundary.
            result['exit_code'] = self.process.poll() if self.process is not None else None
            self.close()
        result['cleanup_exit_code'] = self.process.returncode if self.process is not None else None
        result['transcript'] = list(self.transcript)
        return result


def _verify_acceptance_files(host):
    """Strict LocalHost machine checks; wizard completion needs manual evidence.

    The default diagnostic verifier is not authority for final acceptance.
    No existence-only directory or marker counts as an installed component.
    """
    import configparser
    import json
    from pathlib import Path
    root = Path(host.root).resolve()
    def data(path):
        target = Path(host.abs(path))
        if not target.resolve().is_relative_to(root) or not target.is_file() or target.is_symlink():
            raise ValueError('not a real in-root file')
        text = target.read_text()
        if not text.strip(): raise ValueError('empty file')
        return text
    home = '/home/mks'
    config = home + '/printer_data/config'
    def ini(path):
        parser = configparser.ConfigParser(strict=False)
        parser.read_string(data(path))
        return bool(parser.sections())
    def snapshot():
        path = Path(host.abs(home + '/aio_config_backup'))
        if path.is_symlink() or not path.is_dir(): return False
        return bool(data(home + '/aio_config_backup/printer.cfg'))
    checks = [
        ('aio snapshot', snapshot),
        ('AIO marker', lambda: bool(data(config + '/aoi.ini'))),
        ('Happy Hare source', lambda: bool(data(home + '/Happy-Hare/mmu.py'))),
        ('MMU parameters', lambda: ini(config + '/mmu/mmu_parameters.cfg')),
        ('HelixScreen settings', lambda: isinstance(json.loads(data(home + '/helixscreen/config/settings.json')), dict) and bool(json.loads(data(home + '/helixscreen/config/settings.json')))),
        ('BunnyBox printer config', lambda: '[include box.cfg]' not in data(config + '/printer.cfg') and any(marker in data(config + '/printer.cfg') for marker in ('BunnyBox', '[include mmu/', '[include KAMP/'))),
        ('BunnyBox macro config', lambda: bool(data(config + '/gcode_macro.cfg'))),
        ('saved variables', lambda: ini(config + '/saved_variables.cfg')),
        ('MCU identity', lambda: bool(data(config + '/MCU_ID.cfg'))),
    ]
    results = []
    for name, check in checks:
        try: ok = bool(check())
        except (OSError, ValueError, configparser.Error): ok = False
        results.append({'name': name, 'ok': ok})
    return results

"""Host abstraction for the migration engine.

The engine never touches a real printer in this build: it operates through a
LocalHost rooted at a directory (a lab fixture inside the disposable ARM64
container, or a temporary tree in unit tests). The production SSH adapter is
deliberately not implemented — printer access stays read-only and 'run' is
gated until the user's explicit release.

LocalHost maps absolute printer paths onto a root prefix, applies and verifies ownership
inside a privileged lab namespace, routes service operations through a configurable systemctl
command (the lab's proven ledger shim inside the container), and keeps a
small package registry modelling the qd-q2-system → qidi-q2-system switch.
"""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path


class HostConnectionError(RuntimeError):
    """The transport to the host broke (e.g. SSH connection lost).

    Raised by SSHHost when the connection itself fails; the engine turns
    it into a 'connection-lost' run status that resumes cleanly after
    reconnection because every step is idempotent.
    """


class LocalHost:
    def __init__(self, root: str = "/", systemctl_cmd: tuple = ("systemctl",)):
        self.root = str(root)
        self.systemctl_cmd = tuple(systemctl_cmd)
        self.service_calls: list[list] = []
        self.ownership_intents: list[tuple] = []
        self.package_registry_path = "/var/lib/q2m/package-state.json"

    # -- path mapping ------------------------------------------------------
    def abs(self, path: str) -> str:
        if self.root == "/":
            return path
        return str(Path(self.root) / path.lstrip("/"))

    # -- file operations ---------------------------------------------------
    def exists(self, path: str) -> bool:
        return os.path.lexists(self.abs(path))

    def is_dir(self, path: str) -> bool:
        return os.path.isdir(self.abs(path)) and not os.path.islink(self.abs(path))

    def is_symlink(self, path: str) -> bool:
        return os.path.islink(self.abs(path))

    def readlink(self, path: str) -> str | None:
        target = os.readlink(self.abs(path)) if self.is_symlink(path) else None
        if target is None:
            return None
        # Normalise fixture-prefixed targets back to printer-space paths.
        if self.root != "/" and target.startswith(self.root):
            target = target[len(self.root):]
        return target

    def read_file(self, path: str) -> bytes:
        with open(self.abs(path), "rb") as handle:
            return handle.read()

    def read_text(self, path: str) -> str:
        return self.read_file(path).decode("utf-8", "replace")

    def write_file(self, path: str, data) -> None:
        target = self.abs(path)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        mode = "wb" if isinstance(data, (bytes, bytearray)) else "w"
        with open(target, mode) as handle:
            handle.write(data)

    def mkdir(self, path: str) -> None:
        os.makedirs(self.abs(path), exist_ok=True)

    def listdir(self, path: str) -> list:
        return sorted(os.listdir(self.abs(path)))

    def move(self, source: str, dest: str) -> None:
        os.makedirs(os.path.dirname(self.abs(dest)), exist_ok=True)
        src, dst = self.abs(source), self.abs(dest)
        try:
            os.rename(src, dst)
        except OSError:
            # cross-device or otherwise failing rename: copy + remove
            shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=True)
            shutil.rmtree(src)
            return
        # Overlay filesystems can leave lower-layer content visible at the
        # source path after a successful directory rename (merged-view
        # fusion): copy what is left over and remove the remains.
        if os.path.isdir(src):
            shutil.copytree(src, dst, dirs_exist_ok=True, symlinks=True)
            shutil.rmtree(src)

    def remove(self, path: str) -> None:
        target = self.abs(path)
        if os.path.islink(target) or os.path.isfile(target):
            os.remove(target)
        elif os.path.isdir(target):
            shutil.rmtree(target)

    def copy_tree(self, source_dir: str, dest: str) -> None:
        """Install a reference tree, overwriting existing entries.

        source_dir is an external reference path (never root-mapped); only
        the destination lives inside the host root. Symlinks are preserved
        as symlinks (dpkg-extract semantics for venv links). Existing files
        are replaced; a directory that is in the way of a file is removed
        first. This mirrors 'install -r' semantics and stays robust when a
        component (e.g. /usr/local/bin/klipper_mcu) already exists from an
        earlier install.
        """
        dest_abs = self.abs(dest)
        for root, dirs, files in os.walk(source_dir, followlinks=False):
            rel = os.path.relpath(root, source_dir)
            target_root = dest_abs if rel == "." else os.path.join(dest_abs, rel)
            os.makedirs(target_root, exist_ok=True)
            for name in dirs:
                src_path = os.path.join(root, name)
                if os.path.islink(src_path):
                    dst_path = os.path.join(target_root, name)
                    if os.path.lexists(dst_path):
                        os.remove(dst_path)
                    os.symlink(os.readlink(src_path), dst_path)
            for name in files:
                src_path = os.path.join(root, name)
                dst_path = os.path.join(target_root, name)
                if os.path.isdir(dst_path) and not os.path.islink(dst_path):
                    shutil.rmtree(dst_path)
                elif os.path.lexists(dst_path):
                    os.remove(dst_path)
                if os.path.islink(src_path):
                    os.symlink(os.readlink(src_path), dst_path)
                else:
                    shutil.copy2(src_path, dst_path)

    def copy_within(self, source: str, dest: str) -> None:
        """Copy a tree from one host path to another (both inside the host).

        Used by data_conversion to preserve print files from the sandbox
        into the migrated tree — must run through the host primitives so it
        works remotely (SSHHost) as well.
        """
        if not self.exists(source):
            return
        self.mkdir(dest)
        for root, dirs, files in os.walk(self.abs(source), followlinks=False):
            rel = os.path.relpath(root, self.abs(source))
            target_root = self.abs(dest) if rel == "." else os.path.join(
                self.abs(dest), rel)
            os.makedirs(target_root, exist_ok=True)
            for name in dirs + files:
                src_path = os.path.join(root, name)
                dst_path = os.path.join(target_root, name)
                if os.path.islink(src_path):
                    if os.path.lexists(dst_path):
                        os.remove(dst_path)
                    os.symlink(os.readlink(src_path), dst_path)
                elif os.path.isdir(src_path):
                    os.makedirs(dst_path, exist_ok=True)
                else:
                    shutil.copy2(src_path, dst_path)

    def symlink(self, target: str, linkpath: str) -> None:
        os.symlink(self.abs(target), self.abs(linkpath))

    # -- ownership ----------------------------------------------------------
    def _ownership_targets(self, path, recursive):
        target = Path(self.abs(path))
        # Never follow links out of the selected fixture subtree, including
        # links in parent components. Internal tree symlinks stay untouched.
        for parent in target.relative_to(self.root).parents:
            if (Path(self.root) / parent).is_symlink():
                raise OSError(f"symlink parent for ownership: {path}")

        def visit(item, top=False):
            info = item.lstat()
            if stat.S_ISLNK(info.st_mode) and not top:
                return
            if not (stat.S_ISDIR(info.st_mode) or
                    (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)):
                raise OSError(f"unsafe ownership target: {item}")
            yield item, info
            if recursive and stat.S_ISDIR(info.st_mode):
                for child in sorted(item.iterdir()):
                    yield from visit(child)

        yield from visit(target, top=True)

    @staticmethod
    def _check_owner(path, info, uid, gid, writable):
        if (info.st_uid, info.st_gid) != (uid, gid):
            raise OSError(f"ownership readback mismatch for {path}: "
                          f"{info.st_uid}:{info.st_gid}, expected {uid}:{gid}")
        required = 0o700 if stat.S_ISDIR(info.st_mode) else 0o600
        if writable and info.st_mode & required != required:
            raise OSError(f"insufficient owner mode for {path}: {stat.S_IMODE(info.st_mode):04o}")

    def set_owner(self, path: str, uid: int, gid: int, *, recursive=False,
                  writable=False) -> None:
        """Apply ownership to selected nodes, preserving modes and xattrs."""
        self.ownership_intents.append((path, uid, gid))
        for target, info in self._ownership_targets(path, recursive):
            if (info.st_uid, info.st_gid) != (uid, gid):
                if (info.st_mode & (stat.S_ISUID | stat.S_ISGID) and
                        stat.S_ISREG(info.st_mode)) or (
                        "security.capability" in os.listxattr(target, follow_symlinks=False)):
                    raise OSError(f"unsafe privilege metadata on ownership target: {target}")
                os.chown(target, uid, gid, follow_symlinks=False)
            actual = target.lstat()
            self._check_owner(target, actual, uid, gid, writable)
            if actual.st_mode != info.st_mode:
                raise OSError(f"mode changed during ownership update: {target}")

    def verify_owner(self, path: str, uid: int, gid: int, *, recursive=False,
                     writable=False) -> None:
        for target, info in self._ownership_targets(path, recursive):
            self._check_owner(target, info, uid, gid, writable)

    # -- services ------------------------------------------------------------
    def systemctl(self, *args: str) -> None:
        self.service_calls.append(list(args))
        result = subprocess.run(list(self.systemctl_cmd) + list(args),
                                capture_output=True, text=True, timeout=60)
        if result.returncode != 0:
            raise RuntimeError(f"systemctl {args} failed: {result.stderr.strip()}")

    def service_enabled(self, name: str) -> str:
        result = subprocess.run(list(self.systemctl_cmd) + ["is-enabled", name],
                                capture_output=True, text=True, timeout=60)
        return result.stdout.strip()

    def service_active(self, name: str) -> str:
        result = subprocess.run(list(self.systemctl_cmd) + ["is-active", name],
                                capture_output=True, text=True, timeout=60)
        return result.stdout.strip()

    # -- package registry ------------------------------------------------
    def package_state(self) -> dict:
        # Uses the host PRIMITIVES (exists/read_file) so the registry lives
        # on the same side as the host — locally for LocalHost, remotely
        # for SSHHost.
        if self.exists(self.package_registry_path):
            import json
            raw = self.read_file(self.package_registry_path)
            if isinstance(raw, bytes):
                return json.loads(raw.decode("utf-8", "replace"))
            return json.loads(str(raw))
        return {"packages": {}}

    def _save_package_state(self, state: dict) -> None:
        from .write_safety import require_lab_host
        require_lab_host(self)
        import json
        self.write_file(self.package_registry_path,
                        json.dumps(state, indent=2))

    def install_package(self, name: str, version: str) -> None:
        from .write_safety import require_lab_host
        require_lab_host(self)
        state = self.package_state()
        state["packages"][name] = {"version": version, "status": "installed"}
        self._save_package_state(state)

    def remove_package(self, name: str) -> None:
        from .write_safety import require_lab_host
        require_lab_host(self)
        state = self.package_state()
        state["packages"].pop(name, None)
        self._save_package_state(state)

    def package_version(self, name: str):
        return self.package_state()["packages"].get(name, {}).get("version")

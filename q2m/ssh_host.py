"""Productive SSH host adapter for the migration engine.

SSHHost speaks the same primitive interface as LocalHost (exists, read_file,
write_file, copy_tree, systemctl, package registry, …) but executes every
operation over SSH against a remote target. It is the production transport
for 'q2m run' on the real printer and for the SSH lab proof against a
separate test target.

Safety model:
- The adapter itself performs WRITES on the remote side. It is therefore
  reachable ONLY behind the approval gate (cli.cmd_run with --approve); it
  is never imported or instantiated by the read-only detection paths.
- Connection setup mirrors the established printer access: either an
  existing ControlMaster socket (production: ~/.ssh/qidi-q2-research.sock,
  user mks) or key-based parameters (lab: localhost test target). No
  credentials are stored or logged by this module.

Connection-loss semantics: a lost connection raises HostConnectionError
(ssh exit 255) instead of a generic command failure, so the engine can
report 'connection-lost' — the progress store stays consistent and a new
run resumes idempotently after reconnection (lab-proven: stop of the test
target mid-run, restart, resume completes).
"""

from __future__ import annotations

import base64
import os
import shlex
import subprocess

from .host import HostConnectionError, LocalHost
from .ssh_transport import destination, socket_only_argv, validate_socket


class SSHHost(LocalHost):
    """LocalHost primitive interface executed over SSH.

    Inherits the package-registry logic (which builds on read_file/
    write_file/exists) and overrides every filesystem/service primitive.
    Paths are printer-space absolute paths, no root mapping.
    """

    def __init__(self, target: str, *, port: int = 22, user: str | None = None,
                 socket: str | None = None, identity: str | None = None,
                 known_hosts: str | None = None,
                 systemctl_cmd: tuple = ("systemctl",),
                 connect_timeout: int = 15,
                 pre_command_hook=None):
        # Deliberately NOT calling LocalHost.__init__: the root mapping and
        # the local systemctl command make no sense over SSH.
        _, selected_user = destination(target, user)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("invalid SSH port")
        self.target = target  # preserve the literal caller token
        self.port = port
        self.user = selected_user
        self.socket = validate_socket(socket) if socket is not None else None
        self.identity = identity
        self.known_hosts = known_hosts
        self.systemctl_cmd = tuple(systemctl_cmd)
        self.connect_timeout = connect_timeout
        self.pre_command_hook = pre_command_hook  # lab: simulated break
        self.service_calls: list[list] = []
        self.ownership_intents: list[tuple] = []
        self.package_registry_path = "/var/lib/q2m/package-state.json"
        self.command_log: list[str] = []

    # ------------------------------------------------------------ transport
    def _base_argv(self) -> list:
        argv = ["ssh", "-o", "BatchMode=yes",
                "-o", f"ConnectTimeout={self.connect_timeout}",
                "-o", "StrictHostKeyChecking=accept-new"]
        if self.socket is not None:
            argv += socket_only_argv(self.socket)
        if self.identity:
            argv += ["-i", self.identity]
        if self.known_hosts:
            argv += ["-o", f"UserKnownHostsFile={self.known_hosts}"]
        if self.port != 22:
            argv += ["-p", str(self.port)]
        argv.append(destination(self.target, self.user)[0])
        return argv

    def _run(self, remote_command: str, *, input_bytes: bytes | None = None,
             check: bool = True) -> subprocess.CompletedProcess:
        if self.pre_command_hook is not None:
            self.pre_command_hook(self, remote_command)
        argv = self._base_argv() + [remote_command]
        self.command_log.append(remote_command)
        try:
            result = subprocess.run(argv, input=input_bytes, capture_output=True,
                                    timeout=120)
        except subprocess.TimeoutExpired as error:
            raise HostConnectionError(
                f"SSH command timed out: {remote_command[:120]}") from error
        if result.returncode == 255:
            raise HostConnectionError(
                f"SSH connection lost (exit 255): "
                f"{result.stderr.decode('utf-8', 'replace').strip()[:200]}")
        if check and result.returncode != 0:
            raise RuntimeError(
                f"remote command failed ({result.returncode}): "
                f"{remote_command[:120]} :: "
                f"{result.stderr.decode('utf-8', 'replace').strip()[:200]}")
        return result

    # ------------------------------------------------------------- mapping
    def abs(self, path: str) -> str:
        return path  # no root mapping: remote paths are printer paths

    # ------------------------------------------------------- file primitives
    def exists(self, path: str) -> bool:
        # lexists semantics (like LocalHost): a dangling symlink EXISTS.
        # 'test -e' follows the link and would report a dangling /home/mks
        # symlink as absent, breaking the structure swap.
        return self._run(f"test -e {shlex.quote(path)} -o "
                         f"-L {shlex.quote(path)}", check=False
                         ).returncode == 0

    def is_dir(self, path: str) -> bool:
        return self._run(f"test -d {shlex.quote(path)} && "
                         f"! test -L {shlex.quote(path)}", check=False
                         ).returncode == 0

    def is_symlink(self, path: str) -> bool:
        return self._run(f"test -L {shlex.quote(path)}", check=False
                         ).returncode == 0

    def readlink(self, path: str) -> str | None:
        result = self._run(f"readlink {shlex.quote(path)}", check=False)
        if result.returncode != 0:
            return None
        return result.stdout.decode("utf-8", "replace").strip() or None

    def read_file(self, path: str) -> bytes:
        # base64 keeps binary payloads intact end to end
        result = self._run(f"base64 -w0 {shlex.quote(path)}")
        return base64.b64decode(result.stdout.strip())

    def read_text(self, path: str) -> str:
        return self.read_file(path).decode("utf-8", "replace")

    def write_file(self, path: str, data) -> None:
        if isinstance(data, str):
            data = data.encode("utf-8")
        quoted = shlex.quote(path)
        payload = base64.b64encode(data).decode("ascii")
        self._run(f"mkdir -p {shlex.quote(os.path.dirname(path))} && "
                  f"base64 -d > {quoted}", input_bytes=payload.encode("ascii"))

    def mkdir(self, path: str) -> None:
        self._run(f"mkdir -p {shlex.quote(path)}")

    def listdir(self, path: str) -> list:
        result = self._run(f"ls -A1 {shlex.quote(path)}")
        return sorted(result.stdout.decode("utf-8", "replace").split())

    def move(self, source: str, dest: str) -> None:
        # rename with verification and copy+remove fallback (see LocalHost
        # for the overlay-fusion background; on the printer's ext4 a plain
        # rename is expected to succeed)
        src, dst = shlex.quote(source), shlex.quote(dest)
        self._run(f"mkdir -p {shlex.quote(os.path.dirname(dest))}")
        self._run(f"mv {src} {dst}")
        if self._run(f"test -d {src}", check=False).returncode == 0:
            self._run(f"cp -a {src}/. {dst}/ && rm -rf {src}")

    def remove(self, path: str) -> None:
        self._run(f"rm -rf {shlex.quote(path)}")

    def symlink(self, target: str, linkpath: str) -> None:
        self._run(f"ln -sfn {shlex.quote(target)} {shlex.quote(linkpath)}")

    # -- reference tree install -------------------------------------------
    def copy_tree(self, source_dir: str, dest: str) -> None:
        """Stream a LOCAL reference directory to the remote destination.

        A tar pipe over ssh preserves symlinks and modes; the destination
        is created on the fly. Remote-to-remote copies are not needed by
        the engine. The extract uses --no-same-owner: without it the tar
        would apply the LOCAL uid/gid of the reference files to the
        remote tree (e.g. uid 1000 on /root via the factory complement,
        which sshd's StrictModes then rejects) — reference files must be
        owned by the remote ssh user; the migration's ownership steps
        (mks:netdev) run afterwards anyway.
        """
        tar = subprocess.run(["tar", "-C", source_dir, "-cf", "-", "."],
                             stdout=subprocess.PIPE, check=True)
        argv = self._base_argv() + [
            f"mkdir -p {shlex.quote(dest)} && "
            f"tar -C {shlex.quote(dest)} -xpf - --no-same-owner"]
        self.command_log.append(f"<tar-pipe> -> {dest}")
        result = subprocess.run(argv, input=tar.stdout, capture_output=True,
                                timeout=600)
        if result.returncode == 255:
            raise HostConnectionError(
                "SSH connection lost during copy_tree (tar pipe)")
        if result.returncode != 0:
            raise RuntimeError(
                f"remote tar extract failed ({result.returncode}): "
                f"{result.stderr.decode('utf-8', 'replace').strip()[:200]}")

    def copy_within(self, source: str, dest: str) -> None:
        """Copy a tree between two REMOTE paths (e.g. sandbox -> /home/mks).

        Runs cp -a on the remote side — the print-file preservation in
        data_conversion must not pull files through the local client.
        """
        if not self.exists(source):
            return
        self._run(f"mkdir -p {shlex.quote(dest)} && "
                  f"cp -a {shlex.quote(source)}/. {shlex.quote(dest)}/")

    # -- ownership ----------------------------------------------------------
    def set_owner(self, path: str, uid: int, gid: int) -> None:
        """chown -R on the remote side (klipper must write into the tree)."""
        self.ownership_intents.append((path, uid, gid))
        self._run(f"chown -R {uid}:{gid} {shlex.quote(path)}")

    # -- services ------------------------------------------------------------
    def systemctl(self, *args: str) -> None:
        self.service_calls.append(list(args))
        command = " ".join(shlex.quote(part) for part in
                           list(self.systemctl_cmd) + list(args))
        self._run(command)

    def service_enabled(self, name: str) -> str:
        command = " ".join(shlex.quote(part) for part in
                           list(self.systemctl_cmd) + ["is-enabled", name])
        result = self._run(command, check=False)
        return result.stdout.decode("utf-8", "replace").strip() or "unknown"

    def service_active(self, name: str) -> str:
        command = " ".join(shlex.quote(part) for part in
                           list(self.systemctl_cmd) + ["is-active", name])
        result = self._run(command, check=False)
        return result.stdout.decode("utf-8", "replace").strip() or "unknown"

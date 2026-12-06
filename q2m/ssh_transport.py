"""Strict target parsing and existing-master-only OpenSSH argv.

Primary references: locally installed ssh(1), -F and -S; ssh_config(5),
ControlMaster, ProxyCommand and IdentityAgent. ControlMaster=no alone falls
back to a normal connection. An explicit inert ProxyCommand blocks that path
on EVERY invocation, including a master disappearing after -O check. -F none
prevents local configuration (ProxyJump, Match exec, etc.) from changing this.
No runtime SSH qualification or privilege claim is made by this module.
"""
from __future__ import annotations

import ipaddress
import re
from pathlib import Path


def destination(target: str, user: str | None = None) -> tuple[str, str]:
    """Accept only [user@]hostname or IPv6; preserve accepted tokens literally.

    Embedded and explicit users must agree. No whitespace trimming, case
    rewriting, URI decoding, duplicate-@ repair, or host:port splitting.
    """
    if not isinstance(target, str) or not target or target.count('@') > 1:
        raise ValueError("invalid SSH target: expected [user@]host")
    embedded, host = target.split('@', 1) if '@' in target else (None, target)
    selected = embedded if embedded is not None else user if user is not None else 'mks'
    if user is not None and embedded is not None and user != embedded:
        raise ValueError("conflicting explicit and embedded SSH users")
    if not isinstance(selected, str) or not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_.-]*', selected):
        raise ValueError("invalid SSH user")
    if ':' in host:
        try:
            ipaddress.IPv6Address(host)
        except ValueError as error:
            raise ValueError("invalid SSH IPv6 target; use a separate port option") from error
        if '%' in host:
            raise ValueError("scoped SSH IPv6 targets are not supported")
    elif not re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)*', host):
        raise ValueError("invalid SSH hostname")
    return f'{selected}@{host}', selected


def validate_socket(socket_path: str) -> str:
    if not isinstance(socket_path, str) or not socket_path:
        raise ValueError("an explicit SSH control socket path is required")
    # Only current-user tilde expansion; disallow OpenSSH token/environment
    # expansion and ambiguous relative, parent, or special 'none' paths.
    expanded = str(Path.home()) + socket_path[1:] if socket_path.startswith('~/') else socket_path
    if (not re.fullmatch(r'/[A-Za-z0-9_./-]+', expanded)
            or expanded.endswith('/') or any(p in ('.', '..', '') for p in expanded[1:].split('/'))):
        raise ValueError("invalid SSH control socket path")
    return expanded


def socket_only_argv(socket_path: str) -> list[str]:
    return ['-F', 'none', '-o', 'ControlMaster=no',
            '-o', 'ProxyCommand=/bin/false', '-o', 'IdentityAgent=none',
            '-o', 'CanonicalizeHostname=no', '-S', validate_socket(socket_path)]

"""Write qualification boundary: only directory-rooted local labs qualify.

There is NO qualified production MCU flasher or package adapter in this build.
The MCU simulator and the JSON package registry are lab models, even when
transported over SSH. Approval, adapter labels and simulator subclasses do
not qualify them. A future production path requires implemented adapters AND
independent qualification, with an explicit reviewed change to this boundary.
"""
from pathlib import Path

from .host import LocalHost

PRODUCTION_WRITE_GATE = (
    "PRODUCTION WRITES BLOCKED: MCU flashing is simulated and package changes "
    "use a JSON model. No independently qualified production Flasher/PackageAdapter "
    "exists. --approve cannot override this block; only --lab-root is supported."
)


class ProductionWriteBlocked(RuntimeError):
    """No qualified write path exists for this target."""


def require_lab_host(host) -> None:
    """Fail closed for SSH, unknown transports, subclasses and the live root.

    Use a concrete allowlist rather than inheritable/assignable readiness
    flags: SSHHost inherits LocalHost's JSON registry, not lab isolation.
    This is a qualification gate, not a sandbox for hostile Python callers.
    """
    if (type(host) is not LocalHost
            or '..' in Path(host.root).parts
            or Path(host.root).resolve() == Path('/')):
        raise ProductionWriteBlocked(PRODUCTION_WRITE_GATE)

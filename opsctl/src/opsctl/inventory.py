"""`opsctl inventory sync`: write ansible/inventory/hosts.ini with the live IP.

The server has no Elastic IP, so its public IP changes after every stop/start.
This reads the current IP from EC2 and copies hosts.ini.example to hosts.ini,
replacing ONLY the value of ansible_host.
"""

from __future__ import annotations

import ipaddress
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from opsctl.ec2 import Instance, find_instances
from opsctl.errors import ConfigError, OpsctlError

EXAMPLE_NAME = "hosts.ini.example"
TARGET_NAME = "hosts.ini"

# "<alias> ansible_host=<value>" on a line that is not a comment.
_HOST_LINE = re.compile(
    r"^(?P<prefix>(?!\s*[#;])\s*\S+\s+ansible_host=)(?P<ip>\S+)", re.MULTILINE
)


@dataclass(frozen=True)
class SyncResult:
    ip: str
    old_ip: str | None
    path: Path

    @property
    def ssh_keygen_command(self) -> str | None:
        """The command to forget the old host key, when we know the old IP."""
        if self.old_ip and self.old_ip != self.ip:
            return f"ssh-keygen -R {self.old_ip}"
        return None


def find_running_instance(ec2: Any, project_tag: str) -> Instance:
    """Exactly one running tagged instance with a public IP, or a clear error."""
    running = find_instances(ec2, project_tag, states=("running",))
    if not running:
        raise OpsctlError(
            f"no running instance tagged Project={project_tag}. "
            "Start it first: opsctl ec2 start --yes"
        )
    if len(running) > 1:
        ids = ", ".join(i.id for i in running)
        raise OpsctlError(
            f"{len(running)} running instances are tagged Project={project_tag} "
            f"({ids}); refusing to guess which one to use."
        )
    instance = running[0]
    if not instance.public_ip:
        raise OpsctlError(
            f"instance {instance.id} has no public IP yet (still starting?). "
            "Try again in a minute."
        )
    return instance


def validate_ipv4(value: str) -> str:
    try:
        return str(ipaddress.IPv4Address(value))
    except ipaddress.AddressValueError as err:
        raise OpsctlError(f"AWS returned an invalid IPv4 address: {value!r}") from err


def render_inventory(example_text: str, ip: str) -> str:
    """Return the example text with the first ansible_host value replaced."""
    new_text, count = _HOST_LINE.subn(
        lambda m: f"{m.group('prefix')}{ip}", example_text, count=1
    )
    if count == 0:
        raise ConfigError(
            f"{EXAMPLE_NAME} has no '<name> ansible_host=<ip>' line to fill in"
        )
    return new_text


def read_current_ip(path: Path) -> str | None:
    """The ansible_host value in an existing inventory, if it has one."""
    try:
        match = _HOST_LINE.search(path.read_text(encoding="utf-8"))
    except OSError:
        return None
    return match.group("ip") if match else None


def write_atomically(path: Path, text: str) -> None:
    """Write via a temp file in the same folder, then rename: readers never see a
    half-written inventory, and a crash leaves the old file intact."""
    fd, tmp_name = tempfile.mkstemp(
        dir=path.parent, prefix=".hosts.ini.", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.chmod(tmp_name, 0o644)  # the inventory holds no secrets
        os.replace(tmp_name, path)
    except BaseException:
        Path(tmp_name).unlink(missing_ok=True)
        raise


def sync_inventory(
    ec2: Any, project_tag: str, inventory_dir: Path, *, force: bool = False
) -> SyncResult:
    example = inventory_dir / EXAMPLE_NAME
    target = inventory_dir / TARGET_NAME

    # Cheap local checks first: nothing touches AWS if we would refuse anyway.
    if not inventory_dir.is_dir():
        raise ConfigError(
            f"inventory directory not found: {inventory_dir} "
            "(run from the repo root or set OPSCTL_INVENTORY_DIR)"
        )
    if not example.is_file():
        raise ConfigError(f"template not found: {example}")
    if target.exists() and not force:
        raise ConfigError(
            f"{target} already exists; refusing to overwrite it. "
            "Use --force to replace it (your edits to that file will be lost)."
        )

    instance = find_running_instance(ec2, project_tag)
    ip = validate_ipv4(instance.public_ip or "")
    text = render_inventory(example.read_text(encoding="utf-8"), ip)
    old_ip = read_current_ip(target) if target.exists() else None
    write_atomically(target, text)
    return SyncResult(ip=ip, old_ip=old_ip, path=target)


def render_sync(result: SyncResult) -> str:
    lines = [f"Wrote {result.path} with ansible_host={result.ip}"]
    command = result.ssh_keygen_command
    if command:
        lines.append(
            f"The IP changed ({result.old_ip} -> {result.ip}). Forget the old host key:"
        )
        lines.append(f"    {command}")
    elif result.old_ip == result.ip:
        lines.append("The IP is unchanged, so the SSH host key is still valid.")
    else:
        lines.append(
            "If you connected to this server at a different IP before, forget that "
            "host key:  ssh-keygen -R <old-ip>"
        )
    lines.append("Then verify the new host's fingerprint before running Ansible.")
    return "\n".join(lines)


def sync_payload(result: SyncResult) -> dict[str, Any]:
    return {
        "ok": True,
        "path": str(result.path),
        "ip": result.ip,
        "old_ip": result.old_ip,
        "ssh_keygen_command": result.ssh_keygen_command,
    }

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from opsctl import cli
from opsctl import inventory as inv
from opsctl.errors import ConfigError, OpsctlError
from tests.aws_helpers import ec2_client, launch_instance

runner = CliRunner()
TAGGED = {"Project": "infrapulse", "Name": "infrapulse-server"}

EXAMPLE = """\
# Copy to inventory/hosts.ini (git-ignored) and fill in the real IP:
# Update ansible_host below each time (terraform output instance_public_ip),
[infrapulse]
infrapulse-server ansible_host=203.0.113.10

[infrapulse:vars]
ansible_user=ubuntu
ansible_ssh_private_key_file=~/.ssh/infrapulse
"""


@pytest.fixture
def inventory_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    folder = tmp_path / "inventory"
    folder.mkdir()
    (folder / "hosts.ini.example").write_text(EXAMPLE)
    monkeypatch.setenv("OPSCTL_INVENTORY_DIR", str(folder))
    return folder


def running_ip() -> str:
    """Public IP moto gave the tagged instance (so tests do not hard-code it)."""
    reservations = ec2_client().describe_instances(
        Filters=[{"Name": "tag:Project", "Values": ["infrapulse"]}]
    )["Reservations"]
    return reservations[0]["Instances"][0]["PublicIpAddress"]


# ---- pure functions ----------------------------------------------------------


def test_render_changes_only_the_ip() -> None:
    out = inv.render_inventory(EXAMPLE, "54.1.2.3")
    before, after = EXAMPLE.splitlines(), out.splitlines()
    assert len(before) == len(after)
    changed = [(b, a) for b, a in zip(before, after, strict=True) if b != a]
    assert changed == [
        (
            "infrapulse-server ansible_host=203.0.113.10",
            "infrapulse-server ansible_host=54.1.2.3",
        )
    ]
    assert out.endswith("\n")


def test_render_ignores_comment_lines_that_mention_ansible_host() -> None:
    text = "# web ansible_host=1.1.1.1\n[g]\nweb ansible_host=2.2.2.2\n"
    assert inv.render_inventory(text, "9.9.9.9") == (
        "# web ansible_host=1.1.1.1\n[g]\nweb ansible_host=9.9.9.9\n"
    )


def test_render_keeps_extra_host_variables_on_the_line() -> None:
    text = "web ansible_host=1.1.1.1 ansible_port=2222\n"
    assert inv.render_inventory(text, "9.9.9.9") == (
        "web ansible_host=9.9.9.9 ansible_port=2222\n"
    )


def test_render_without_a_host_line_is_an_error() -> None:
    with pytest.raises(ConfigError, match="ansible_host"):
        inv.render_inventory("[infrapulse]\n", "9.9.9.9")


@pytest.mark.parametrize("bad", ["", "not-an-ip", "999.1.1.1", "2001:db8::1", "1.2.3"])
def test_ipv4_validation(bad: str) -> None:
    with pytest.raises(OpsctlError):
        inv.validate_ipv4(bad)


def test_ssh_keygen_hint() -> None:
    path = Path("x")
    assert inv.SyncResult("2.2.2.2", "1.1.1.1", path).ssh_keygen_command == (
        "ssh-keygen -R 1.1.1.1"
    )
    assert inv.SyncResult("2.2.2.2", "2.2.2.2", path).ssh_keygen_command is None
    assert inv.SyncResult("2.2.2.2", None, path).ssh_keygen_command is None
    assert "ssh-keygen -R <old-ip>" in inv.render_sync(
        inv.SyncResult("2.2.2.2", None, path)
    )


def test_atomic_write_leaves_no_temp_files(tmp_path: Path) -> None:
    target = tmp_path / "hosts.ini"
    inv.write_atomically(target, "hello\n")
    assert target.read_text() == "hello\n"
    assert oct(target.stat().st_mode & 0o777) == "0o644"
    assert [p.name for p in tmp_path.iterdir()] == ["hosts.ini"]


def test_atomic_write_failure_keeps_old_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "hosts.ini"
    target.write_text("old\n")

    def boom(*_: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(inv.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        inv.write_atomically(target, "new\n")
    assert target.read_text() == "old\n"
    assert [p.name for p in tmp_path.iterdir()] == ["hosts.ini"]  # temp file removed


def test_running_instance_without_public_ip_is_reported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = inv.Instance("i-1", "n", "running", "t3.micro", None, TAGGED)
    monkeypatch.setattr(inv, "find_instances", lambda *a, **k: [fake])
    with pytest.raises(OpsctlError, match="no public IP"):
        inv.find_running_instance(object(), "infrapulse")


# ---- CLI with moto -----------------------------------------------------------------


@pytest.mark.usefixtures("aws")
def test_sync_writes_inventory_from_the_example(inventory_dir: Path) -> None:
    launch_instance(TAGGED)
    ip = running_ip()
    result = runner.invoke(cli.app, ["inventory", "sync"])
    assert result.exit_code == 0, result.output
    written = (inventory_dir / "hosts.ini").read_text()
    assert f"infrapulse-server ansible_host={ip}" in written
    assert "203.0.113.10" not in written
    assert "ansible_user=ubuntu" in written
    assert "ssh-keygen -R <old-ip>" in result.output  # no previous file: generic hint


@pytest.mark.usefixtures("aws")
def test_sync_refuses_to_overwrite_and_never_calls_aws(
    inventory_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing = inventory_dir / "hosts.ini"
    existing.write_text("my custom edits\n")

    class ExplodingClient:
        """Building a boto client makes no network call; USING it does."""

        def __getattr__(self, name: str) -> None:
            raise AssertionError(
                f"AWS was contacted ({name}) although sync must refuse"
            )

    monkeypatch.setattr(cli, "make_ec2_client", lambda settings: ExplodingClient())
    result = runner.invoke(cli.app, ["inventory", "sync"])
    assert result.exit_code == 2
    assert "--force" in result.output
    assert existing.read_text() == "my custom edits\n"  # untouched


@pytest.mark.usefixtures("aws")
def test_force_overwrites_and_prints_ssh_keygen_for_the_old_ip(
    inventory_dir: Path,
) -> None:
    launch_instance(TAGGED)
    ip = running_ip()
    (inventory_dir / "hosts.ini").write_text("web ansible_host=198.51.100.7\n")
    result = runner.invoke(cli.app, ["inventory", "sync", "--force", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["old_ip"] == "198.51.100.7"
    assert data["ip"] == ip
    assert data["ssh_keygen_command"] == "ssh-keygen -R 198.51.100.7"
    assert ip in (inventory_dir / "hosts.ini").read_text()


@pytest.mark.usefixtures("aws")
def test_force_with_unchanged_ip_says_so(inventory_dir: Path) -> None:
    launch_instance(TAGGED)
    ip = running_ip()
    (inventory_dir / "hosts.ini").write_text(f"web ansible_host={ip}\n")
    result = runner.invoke(cli.app, ["inventory", "sync", "--force"])
    assert result.exit_code == 0
    assert "unchanged" in result.output
    assert "ssh-keygen -R" not in result.output


@pytest.mark.usefixtures("aws")
def test_no_running_instance_exit_1_and_nothing_written(inventory_dir: Path) -> None:
    launch_instance(TAGGED, state="stopped")
    result = runner.invoke(cli.app, ["inventory", "sync"])
    assert result.exit_code == 1
    assert "no running instance" in result.output
    assert not (inventory_dir / "hosts.ini").exists()


@pytest.mark.usefixtures("aws")
def test_untagged_running_instance_is_not_used(inventory_dir: Path) -> None:
    launch_instance({"Name": "untagged"})
    assert runner.invoke(cli.app, ["inventory", "sync"]).exit_code == 1
    assert not (inventory_dir / "hosts.ini").exists()


@pytest.mark.usefixtures("aws")
def test_two_running_instances_are_ambiguous(inventory_dir: Path) -> None:
    launch_instance(TAGGED)
    launch_instance({"Project": "infrapulse", "Name": "second"})
    result = runner.invoke(cli.app, ["inventory", "sync"])
    assert result.exit_code == 1
    assert "refusing to guess" in result.output
    assert not (inventory_dir / "hosts.ini").exists()


@pytest.mark.usefixtures("aws")
def test_missing_template_and_directory_exit_2(
    inventory_dir: Path, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (inventory_dir / "hosts.ini.example").unlink()
    result = runner.invoke(cli.app, ["inventory", "sync"])
    assert result.exit_code == 2
    assert "template not found" in result.output
    monkeypatch.setenv("OPSCTL_INVENTORY_DIR", str(tmp_path / "missing"))
    result = runner.invoke(cli.app, ["inventory", "sync"])
    assert result.exit_code == 2
    assert "inventory directory not found" in result.output

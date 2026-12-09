import json

import pytest
from typer.testing import CliRunner

from opsctl import cli
from opsctl.clients import make_ec2_client
from opsctl.config import Settings
from opsctl.ec2 import (
    Instance,
    assert_managed,
    change_state,
    find_instances,
    select_targets,
)
from opsctl.errors import ConfigError
from tests.aws_helpers import instance_state, launch_instance

runner = CliRunner()
TAGGED = {"Project": "infrapulse", "Name": "infrapulse-server"}


def ec2():
    return make_ec2_client(Settings())


# ---- finding instances -------------------------------------------------------------


@pytest.mark.usefixtures("aws")
def test_status_lists_only_instances_with_the_exact_project_tag() -> None:
    mine = launch_instance(TAGGED)
    launch_instance({"Name": "no-project-tag"})
    launch_instance({"Project": "someone-else"})
    launch_instance({"project": "infrapulse"})  # tag KEYS are case sensitive
    found = find_instances(ec2(), "infrapulse")
    assert [i.id for i in found] == [mine]
    assert found[0].name == "infrapulse-server"
    assert found[0].type == "t3.micro"
    assert found[0].state == "running"


@pytest.mark.usefixtures("aws")
def test_terminated_instances_are_ignored() -> None:
    launch_instance(TAGGED, state="terminated")
    assert find_instances(ec2(), "infrapulse") == []


@pytest.mark.usefixtures("aws")
def test_pagination_across_several_pages() -> None:
    ids = {
        launch_instance({"Project": "infrapulse", "Name": f"n{i}"}) for i in range(7)
    }
    launch_instance({"Name": "other"})
    found = find_instances(ec2(), "infrapulse", page_size=5)  # EC2 minimum page size
    assert {i.id for i in found} == ids
    assert len(found) == 7


# ---- the guard ---------------------------------------------------------------------


def make_instance(instance_id: str, tags: dict[str, str]) -> Instance:
    return Instance(instance_id, "n", "running", "t3.micro", None, tags)


def test_select_targets_refuses_unmanaged_ids_wholesale() -> None:
    managed = [make_instance("i-1", TAGGED)]
    with pytest.raises(ConfigError, match="i-2"):
        select_targets(managed, ["i-1", "i-2"])  # one bad id refuses everything
    assert select_targets(managed, None) == managed
    assert select_targets(managed, ["i-1", "i-1"]) == managed  # duplicates collapse


def test_assert_managed_is_a_second_line_of_defence() -> None:
    assert_managed([make_instance("i-1", TAGGED)], "infrapulse")
    with pytest.raises(ConfigError, match="i-9"):
        assert_managed([make_instance("i-9", {"Project": "other"})], "infrapulse")
    with pytest.raises(ConfigError):
        assert_managed([make_instance("i-9", {})], "infrapulse")


@pytest.mark.usefixtures("aws")
def test_stop_touches_only_tagged_instances() -> None:
    mine = launch_instance(TAGGED)
    untagged = launch_instance({"Name": "untagged"})
    foreign = launch_instance({"Project": "someone-else"})
    result = change_state(ec2(), "stop", "infrapulse")
    assert [c.instance.id for c in result.changes] == [mine]
    assert instance_state(mine) in ("stopping", "stopped")
    assert instance_state(untagged) == "running"
    assert instance_state(foreign) == "running"


@pytest.mark.usefixtures("aws")
def test_explicit_untagged_id_is_refused_and_nothing_changes() -> None:
    mine = launch_instance(TAGGED)
    untagged = launch_instance({"Name": "untagged"})
    with pytest.raises(ConfigError, match=untagged):
        change_state(ec2(), "stop", "infrapulse", instance_ids=[mine, untagged])
    assert instance_state(mine) == "running"  # the valid one was not touched either
    assert instance_state(untagged) == "running"


@pytest.mark.usefixtures("aws")
def test_unknown_instance_id_is_refused() -> None:
    launch_instance(TAGGED)
    with pytest.raises(ConfigError, match="i-0123456789abcdef0"):
        change_state(ec2(), "start", "infrapulse", instance_ids=["i-0123456789abcdef0"])


# ---- start / stop behaviour --------------------------------------------------------


@pytest.mark.usefixtures("aws")
def test_dry_run_sends_nothing() -> None:
    mine = launch_instance(TAGGED)
    result = change_state(ec2(), "stop", "infrapulse", dry_run=True)
    assert result.dry_run
    assert [c.instance.id for c in result.changes] == [mine]
    assert instance_state(mine) == "running"


@pytest.mark.usefixtures("aws")
def test_start_brings_back_a_stopped_instance() -> None:
    mine = launch_instance(TAGGED, state="stopped")
    result = change_state(ec2(), "start", "infrapulse")
    assert [(c.from_state, c.to_state) for c in result.changes] == [
        ("stopped", "pending")
    ]
    assert instance_state(mine) in ("pending", "running")


@pytest.mark.usefixtures("aws")
def test_wrong_state_is_skipped_not_an_error() -> None:
    mine = launch_instance(TAGGED)  # already running
    result = change_state(ec2(), "start", "infrapulse")
    assert result.changes == []
    assert [s.instance.id for s in result.skipped] == [mine]
    assert "needs stopped" in result.skipped[0].reason


@pytest.mark.usefixtures("aws")
def test_no_instances_at_all_is_not_an_error() -> None:
    result = change_state(ec2(), "stop", "infrapulse")
    assert result.changes == [] and result.skipped == []


# ---- CLI ---------------------------------------------------------------------------


@pytest.mark.usefixtures("aws")
def test_cli_status_table_json_and_exit_codes() -> None:
    assert runner.invoke(cli.app, ["ec2", "status"]).exit_code == 1  # nothing yet
    launch_instance(TAGGED)
    result = runner.invoke(cli.app, ["ec2", "status"])
    assert result.exit_code == 0, result.output
    assert "infrapulse-server" in result.output
    data = json.loads(runner.invoke(cli.app, ["ec2", "status", "--json"]).output)
    assert data["ok"] is True
    assert data["instances"][0]["state"] == "running"


@pytest.mark.usefixtures("aws")
@pytest.mark.parametrize("action", ["start", "stop"])
def test_cli_requires_yes(action: str) -> None:
    mine = launch_instance(TAGGED)
    result = runner.invoke(cli.app, ["ec2", action])
    assert result.exit_code == 2
    assert "--yes" in result.output
    assert instance_state(mine) == "running"


@pytest.mark.usefixtures("aws")
def test_cli_stop_dry_run_then_yes() -> None:
    mine = launch_instance(TAGGED)
    dry = runner.invoke(cli.app, ["ec2", "stop", "--dry-run"])
    assert dry.exit_code == 0
    assert "DRY RUN" in dry.output
    assert instance_state(mine) == "running"
    real = runner.invoke(cli.app, ["ec2", "stop", "--yes", "--json"])
    assert real.exit_code == 0, real.output
    assert json.loads(real.output)["changed"][0]["id"] == mine
    assert instance_state(mine) in ("stopping", "stopped")


@pytest.mark.usefixtures("aws")
def test_cli_refuses_untagged_instance_id_exit_2() -> None:
    untagged = launch_instance({"Name": "untagged"})
    result = runner.invoke(cli.app, ["ec2", "stop", "--yes", "--instance-id", untagged])
    assert result.exit_code == 2
    assert "refusing" in result.output
    assert instance_state(untagged) == "running"


@pytest.mark.usefixtures("aws")
def test_cli_instance_id_option_is_repeatable() -> None:
    a = launch_instance({"Project": "infrapulse", "Name": "a"})
    b = launch_instance({"Project": "infrapulse", "Name": "b"})
    c = launch_instance({"Project": "infrapulse", "Name": "c"})
    args = ["ec2", "stop", "--yes", "--instance-id", a, "--instance-id", b]
    assert runner.invoke(cli.app, args).exit_code == 0
    assert instance_state(a) in ("stopping", "stopped")
    assert instance_state(b) in ("stopping", "stopped")
    assert instance_state(c) == "running"  # not requested


@pytest.mark.usefixtures("aws")
def test_cli_custom_project_tag_is_respected(monkeypatch: pytest.MonkeyPatch) -> None:
    other = launch_instance({"Project": "staging"})
    mine = launch_instance(TAGGED)
    monkeypatch.setenv("OPSCTL_PROJECT_TAG", "staging")
    assert runner.invoke(cli.app, ["ec2", "stop", "--yes"]).exit_code == 0
    assert instance_state(other) in ("stopping", "stopped")
    assert instance_state(mine) == "running"


def test_cli_missing_credentials_is_a_config_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No credentials anywhere: exit 2 with a helpful message, no traceback."""
    for name in (
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "AWS_SECURITY_TOKEN",
    ):
        monkeypatch.delenv(name)
    result = runner.invoke(cli.app, ["ec2", "status"])
    assert result.exit_code == 2
    assert "credentials" in result.output

"""Keep the documentation honest: the IAM policy and the variable table are tested."""

import json
import re
from pathlib import Path

README = (Path(__file__).parents[1] / "README.md").read_text()
CONFIG = (Path(__file__).parents[1] / "src" / "opsctl" / "config.py").read_text()


def policy() -> dict:
    section = README.split("## Minimal IAM policy", 1)[1]
    block = re.search(r"```json\n(.*?)\n```", section, re.DOTALL)
    assert block, "no JSON policy block found"
    return json.loads(block.group(1))


def as_list(value: object) -> list:
    return value if isinstance(value, list) else [value]


def test_policy_is_valid_and_has_no_wildcard_actions() -> None:
    statements = policy()["Statement"]
    for statement in statements:
        assert statement["Effect"] == "Allow"
        for action in as_list(statement["Action"]):
            assert not action.endswith("*"), f"wildcard action {action}"


def test_only_describe_instances_uses_a_wildcard_resource() -> None:
    for statement in policy()["Statement"]:
        if "*" in as_list(statement["Resource"]):
            assert as_list(statement["Action"]) == ["ec2:DescribeInstances"]


def test_start_and_stop_are_limited_by_the_project_tag() -> None:
    changing = [
        s
        for s in policy()["Statement"]
        if any(
            a in ("ec2:StartInstances", "ec2:StopInstances")
            for a in as_list(s["Action"])
        )
    ]
    assert len(changing) == 1
    assert changing[0]["Condition"]["StringEquals"] == {
        "aws:ResourceTag/Project": "infrapulse"
    }


def test_s3_access_is_read_only_and_on_one_bucket() -> None:
    for statement in policy()["Statement"]:
        for action in as_list(statement["Action"]):
            if action.startswith("s3:"):
                assert action.startswith(("s3:Get", "s3:List"))
        for resource in as_list(statement["Resource"]):
            if resource.startswith("arn:aws:s3:::"):
                assert resource.startswith("arn:aws:s3:::infrapulse-backups-REPLACE")


def test_every_environment_variable_is_documented() -> None:
    used = set(re.findall(r"OPSCTL_[A-Z_]+", CONFIG))
    documented = set(re.findall(r"`(OPSCTL_[A-Z_]+)`", README))
    assert used, "found no variables in config.py"
    assert used <= documented, f"undocumented: {sorted(used - documented)}"

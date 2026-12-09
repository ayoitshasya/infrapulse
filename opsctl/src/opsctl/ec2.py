"""`opsctl ec2`: show, start and stop the InfraPulse instances.

Safety: these functions can only ever touch instances tagged Project=<tag>.
Three layers enforce that:
  1. the API query itself filters on the tag, so other instances are never fetched;
  2. explicit instance IDs from the user must be in that tagged set, otherwise the
     whole request is refused and nothing at all is changed;
  3. immediately before start/stop, every target is checked once more.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from opsctl.awserrors import aws_errors
from opsctl.errors import ConfigError
from opsctl.output import render_table

TAG_KEY = "Project"
# terminated and shutting-down instances are gone for our purposes
ACTIVE_STATES = ("pending", "running", "stopping", "stopped")

Action = Literal["start", "stop"]
# the state an instance must be in for the action to make sense, and the result
_REQUIRED_STATE: dict[Action, str] = {"start": "stopped", "stop": "running"}


@dataclass(frozen=True)
class Instance:
    id: str
    name: str
    state: str
    type: str
    public_ip: str | None
    tags: dict[str, str] = field(default_factory=dict)

    def is_managed(self, project_tag: str) -> bool:
        return self.tags.get(TAG_KEY) == project_tag


@dataclass(frozen=True)
class Change:
    instance: Instance
    from_state: str
    to_state: str


@dataclass(frozen=True)
class Skipped:
    instance: Instance
    reason: str


@dataclass(frozen=True)
class ChangeResult:
    action: Action
    dry_run: bool
    changes: list[Change]
    skipped: list[Skipped]


def _instance_from_api(raw: dict[str, Any]) -> Instance:
    tags = {t["Key"]: t["Value"] for t in raw.get("Tags", [])}
    return Instance(
        id=raw["InstanceId"],
        name=tags.get("Name", ""),
        state=raw["State"]["Name"],
        type=raw["InstanceType"],
        public_ip=raw.get("PublicIpAddress"),
        tags=tags,
    )


def find_instances(
    ec2: Any,
    project_tag: str,
    states: Sequence[str] = ACTIVE_STATES,
    page_size: int | None = None,
) -> list[Instance]:
    """Instances tagged Project=<project_tag> in the given states.

    describe_instances is paginated, so the paginator is used. `page_size`
    (EC2 minimum 5) lets tests force several pages.
    """
    filters = [
        {"Name": f"tag:{TAG_KEY}", "Values": [project_tag]},
        {"Name": "instance-state-name", "Values": list(states)},
    ]
    pagination: dict[str, int] = {"PageSize": page_size} if page_size else {}
    found: list[Instance] = []
    with aws_errors("describing EC2 instances"):
        paginator = ec2.get_paginator("describe_instances")
        for page in paginator.paginate(Filters=filters, PaginationConfig=pagination):
            for reservation in page.get("Reservations", []):
                found.extend(_instance_from_api(i) for i in reservation["Instances"])
    return sorted(found, key=lambda i: (i.name, i.id))


def select_targets(
    managed: list[Instance], requested_ids: Sequence[str] | None
) -> list[Instance]:
    """Layer 2: explicit IDs must all be managed instances, else refuse everything."""
    if not requested_ids:
        return managed
    by_id = {i.id: i for i in managed}
    refused = sorted(set(requested_ids) - set(by_id))
    if refused:
        raise ConfigError(
            f"refusing to act: {', '.join(refused)} "
            f"{'is' if len(refused) == 1 else 'are'} not an instance tagged "
            f"{TAG_KEY}=<project> (or does not exist). Nothing was changed."
        )
    return [by_id[i] for i in dict.fromkeys(requested_ids)]


def assert_managed(instances: Sequence[Instance], project_tag: str) -> None:
    """Layer 3: last check right before an API call that changes state."""
    for instance in instances:
        if not instance.is_managed(project_tag):
            raise ConfigError(
                f"refusing to touch {instance.id}: it does not carry the tag "
                f"{TAG_KEY}={project_tag}"
            )


def change_state(
    ec2: Any,
    action: Action,
    project_tag: str,
    *,
    instance_ids: Sequence[str] | None = None,
    dry_run: bool = False,
) -> ChangeResult:
    """Start or stop tagged instances. With dry_run nothing is sent to AWS."""
    managed = find_instances(ec2, project_tag)
    targets = select_targets(managed, instance_ids)

    required = _REQUIRED_STATE[action]
    eligible = [i for i in targets if i.state == required]
    skipped = [
        Skipped(i, f"state is {i.state}, {action} needs {required}")
        for i in targets
        if i.state != required
    ]
    assert_managed(eligible, project_tag)

    target_state = "running" if action == "start" else "stopped"
    if dry_run or not eligible:
        changes = [Change(i, i.state, target_state) for i in eligible]
        return ChangeResult(action, dry_run, changes, skipped)

    ids = [i.id for i in eligible]
    with aws_errors(f"{action} instances"):
        if action == "start":
            response = ec2.start_instances(InstanceIds=ids)
            key = "StartingInstances"
        else:
            response = ec2.stop_instances(InstanceIds=ids)
            key = "StoppingInstances"
    by_id = {i.id: i for i in eligible}
    changes = [
        Change(
            by_id[r["InstanceId"]],
            r["PreviousState"]["Name"],
            r["CurrentState"]["Name"],
        )
        for r in response[key]
    ]
    return ChangeResult(action, False, changes, skipped)


# ---- presentation ---------------------------------------------------------------


def status_payload(instances: list[Instance]) -> dict[str, Any]:
    return {
        "ok": bool(instances),
        "instances": [
            {
                "id": i.id,
                "name": i.name,
                "state": i.state,
                "type": i.type,
                "public_ip": i.public_ip,
            }
            for i in instances
        ],
    }


def render_status(instances: list[Instance], project_tag: str) -> str:
    if not instances:
        return f"No instances tagged {TAG_KEY}={project_tag} found."
    rows = [
        {
            "id": i.id,
            "name": i.name,
            "state": i.state,
            "type": i.type,
            "public_ip": i.public_ip,
        }
        for i in instances
    ]
    return render_table(["id", "name", "state", "type", "public_ip"], rows)


def change_payload(result: ChangeResult) -> dict[str, Any]:
    return {
        "ok": True,
        "action": result.action,
        "dry_run": result.dry_run,
        "changed": [
            {
                "id": c.instance.id,
                "name": c.instance.name,
                "from": c.from_state,
                "to": c.to_state,
            }
            for c in result.changes
        ],
        "skipped": [{"id": s.instance.id, "reason": s.reason} for s in result.skipped],
    }


def render_change(result: ChangeResult) -> str:
    verb = {"start": "start", "stop": "stop"}[result.action]
    lines = []
    if result.dry_run:
        lines.append(f"DRY RUN: nothing was sent to AWS. Would {verb}:")
    elif result.changes:
        lines.append(f"Requested {verb} for:")
    if result.changes:
        rows = [
            {
                "id": c.instance.id,
                "name": c.instance.name,
                "from": c.from_state,
                "to": c.to_state,
            }
            for c in result.changes
        ]
        lines.append(render_table(["id", "name", "from", "to"], rows))
    else:
        lines.append(f"Nothing to {verb}.")
    for s in result.skipped:
        lines.append(f"skipped {s.instance.id}: {s.reason}")
    return "\n".join(lines)

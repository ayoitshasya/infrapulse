import json
from datetime import timedelta

from opsctl.output import humanize_age, humanize_size, render_json, render_table


def test_table_aligns_columns_and_marks_missing_values() -> None:
    text = render_table(
        ["name", "state"],
        [{"name": "app", "state": "running"}, {"name": "grafana-long", "state": None}],
    )
    lines = text.splitlines()
    assert lines[0].startswith("NAME")
    assert lines[1].startswith("----")
    assert lines[2] == "app           running"
    assert lines[3] == "grafana-long  -"


def test_table_with_no_rows_still_shows_headers() -> None:
    assert render_table(["a", "b"], []).splitlines()[0] == "A  B"


def test_table_renders_booleans() -> None:
    assert "yes" in render_table(["ok"], [{"ok": True}])
    assert "no" in render_table(["ok"], [{"ok": False}])


def test_json_is_valid_and_handles_non_json_types() -> None:
    from datetime import datetime

    payload = {"when": datetime(2026, 1, 2, 3, 4, 5)}
    assert json.loads(render_json(payload)) == {"when": "2026-01-02 03:04:05"}


def test_humanize_age() -> None:
    assert humanize_age(timedelta(seconds=40)) == "40s"
    assert humanize_age(timedelta(minutes=5, seconds=2)) == "5m 2s"
    assert humanize_age(timedelta(hours=5, minutes=12)) == "5h 12m"
    assert humanize_age(timedelta(days=3, hours=4)) == "3d 4h"
    assert humanize_age(timedelta(seconds=-5)) == "0s"


def test_humanize_size() -> None:
    assert humanize_size(10) == "10 B"
    assert humanize_size(1536) == "1.5 KiB"
    assert humanize_size(5 * 1024 * 1024) == "5.0 MiB"

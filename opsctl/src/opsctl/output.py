"""Formatting helpers: aligned text tables, JSON, and human friendly units."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from datetime import timedelta
from typing import Any


def render_table(columns: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> str:
    """Render rows as a plain aligned table. Missing values show as '-'."""
    cells = [[_cell(row.get(col)) for col in columns] for row in rows]
    headers = [col.upper().replace("_", " ") for col in columns]
    widths = [
        max(len(headers[i]), *(len(line[i]) for line in cells))
        if cells
        else len(headers[i])
        for i in range(len(columns))
    ]

    def fmt(values: Sequence[str]) -> str:
        return "  ".join(
            v.ljust(w) for v, w in zip(values, widths, strict=True)
        ).rstrip()

    lines = [fmt(headers), fmt(["-" * w for w in widths])]
    lines.extend(fmt(line) for line in cells)
    return "\n".join(lines)


def _cell(value: Any) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def render_json(payload: Any) -> str:
    """Stable, readable JSON (dates and other objects become strings)."""
    return json.dumps(payload, indent=2, sort_keys=False, default=str)


def humanize_age(delta: timedelta) -> str:
    """'3d 4h', '5h 12m', '40s'. Negative deltas (clock skew) show as '0s'."""
    seconds = max(int(delta.total_seconds()), 0)
    days, rest = divmod(seconds, 86400)
    hours, rest = divmod(rest, 3600)
    minutes, secs = divmod(rest, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def humanize_size(size: int) -> str:
    """1536 -> '1.5 KiB'."""
    value = float(size)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if value < 1024 or unit == "TiB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    raise AssertionError("unreachable")

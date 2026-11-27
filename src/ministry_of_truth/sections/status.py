from __future__ import annotations

import asyncio
import math

from .base import Context

IGNORED_ALERTS = {"Watchdog", "InfoInhibitor"}
Q_ALERTS = 'ALERTS{alertstate="firing"}'
Q_DISK = (
    '1 - node_filesystem_avail_bytes{mountpoint="/mnt/pool-data"}'
    ' / node_filesystem_size_bytes{mountpoint="/mnt/pool-data"}'
)
Q_STALE = "time() - homelab_collector_last_success_timestamp_seconds > 900"
_RANK = {"critical": 2, "warning": 1}


class _QueryFailed(RuntimeError):
    pass


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'' if n == 1 else 's'}"


def _entry(item: object) -> tuple[dict, float] | None:
    """Return (labels, numeric value) for a well-formed, finite sample, else None."""
    if not isinstance(item, dict):
        return None
    metric, value = item.get("metric"), item.get("value")
    if not isinstance(metric, dict) or not isinstance(value, (list, tuple)) or len(value) < 2:
        return None
    try:
        number = float(value[1])
    except (TypeError, ValueError):
        return None
    return (metric, number) if math.isfinite(number) else None


def summarize(alerts: list[dict], disk: list[dict], stale: list[dict]) -> dict:
    by_name: dict[str, str] = {}
    for item in alerts:
        entry = _entry(item)
        name = entry[0].get("alertname") if entry else None
        if not isinstance(name, str) or name in IGNORED_ALERTS:
            continue
        severity = entry[0].get("severity", "")
        severity = severity if isinstance(severity, str) else ""
        if name not in by_name or _RANK.get(severity, 0) > _RANK.get(by_name[name], 0):
            by_name[name] = severity
    firing = [{"name": n, "severity": by_name[n]} for n in sorted(by_name)]

    stale_names = sorted(
        {str(e[0].get("collector", "?")) for e in map(_entry, stale) if e is not None}
    )
    disk_values = [e[1] for e in map(_entry, disk) if e is not None]
    disk_pct = round(max(disk_values) * 100, 1) if disk_values else None

    parts = []
    if firing:
        parts.append(f"{_plural(len(firing), 'alert')} firing")
    if stale_names:
        parts.append(_plural(len(stale_names), "stale collector"))
    ok = not parts
    return {
        "ok": ok,
        "verdict": "All green" if ok else ", ".join(parts),
        "alerts": firing,
        "disk_pct": disk_pct,
        "stale": stale_names,
    }


class StatusSection:
    name = "status"
    title = "Homelab"
    timeout = 20.0

    async def fetch(self, ctx: Context) -> dict:
        base = ctx.settings.prometheus_url + "/api/v1/query"

        async def query(expr: str) -> list[dict]:
            response = await ctx.http.get(base, params={"query": expr})
            response.raise_for_status()
            try:
                body = response.json()
                result = body["data"]["result"]
                failed = body.get("status") == "error" or not isinstance(result, list)
            except (ValueError, KeyError, TypeError, AttributeError):
                failed = True
            if failed:
                raise _QueryFailed("Prometheus query failed")
            return result

        alerts, disk, stale = await asyncio.gather(query(Q_ALERTS), query(Q_DISK), query(Q_STALE))
        return summarize(alerts, disk, stale)

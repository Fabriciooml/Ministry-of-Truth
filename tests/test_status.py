import httpx
import pytest
import respx

from ministry_of_truth.sections import REGISTRY
from ministry_of_truth.sections.status import StatusSection, summarize


def alert(name, sev="warning"):
    return {"metric": {"alertname": name, "severity": sev}, "value": [0, "1"]}


def test_all_green_ignores_watchdog():
    out = summarize(
        [alert("Watchdog", "none"), alert("InfoInhibitor", "none")],
        [{"metric": {}, "value": [0, "0.4123"]}],
        [],
    )
    assert out == {"ok": True, "verdict": "All green", "alerts": [], "disk_pct": 41.2, "stale": []}


def test_alerts_and_stale_collectors_reported():
    out = summarize(
        [alert("ZpoolUsageHigh"), alert("DiskSmartUnhealthy", "critical")],
        [],
        [{"metric": {"collector": "smart"}, "value": [0, "1200"]}],
    )
    assert out["ok"] is False
    assert out["verdict"] == "2 alerts firing, 1 stale collector"
    assert [a["name"] for a in out["alerts"]] == ["DiskSmartUnhealthy", "ZpoolUsageHigh"]
    assert out["stale"] == ["smart"] and out["disk_pct"] is None


def test_plural_forms():
    stale = [{"metric": {"collector": c}, "value": [0, "1000"]} for c in ("b", "a")]
    out = summarize([alert("X")], [], stale)
    assert out["verdict"] == "1 alert firing, 2 stale collectors"
    assert out["stale"] == ["a", "b"]
    assert summarize([], [], stale[:1])["verdict"] == "1 stale collector"


def test_duplicate_alert_names_collapse_keeping_highest_severity():
    out = summarize(
        [alert("A", "warning"), alert("A", "critical"), alert("A", "info"), alert("B", "info")],
        [],
        [],
    )
    assert out["alerts"] == [
        {"name": "A", "severity": "critical"},
        {"name": "B", "severity": "info"},
    ]
    assert out["verdict"] == "2 alerts firing"


def test_malformed_entries_skipped():
    bad = [
        {},
        {"metric": {}},
        {"value": [0, "1"]},
        {"metric": {"alertname": "NoValue"}},
        {"metric": {"alertname": "Short"}, "value": [0]},
        {"metric": "nope", "value": [0, "1"]},
        None,
        "x",
    ]
    out = summarize(
        bad + [alert("Real")],
        bad + [{"metric": {}, "value": [0, "NaN"]}, {"metric": {}, "value": [0, "0.5"]}],
        bad + [{"metric": {"collector": "smart"}, "value": [0, "1200"]}],
    )
    assert [a["name"] for a in out["alerts"]] == ["Real"]
    assert out["disk_pct"] == 50.0
    assert out["stale"] == ["smart"]


def test_stale_without_collector_label_and_non_numeric_value():
    out = summarize([], [], [{"metric": {}, "value": [0, "1200"]}])
    assert out["stale"] == ["?"]


@pytest.mark.parametrize("value", ["NaN", "+Inf", "-Inf", "abc"])
def test_non_finite_disk_is_none(value):
    assert summarize([], [{"metric": {}, "value": [0, value]}], [])["disk_pct"] is None


def test_empty_disk_is_none():
    assert summarize([], [], [])["disk_pct"] is None


@respx.mock
async def test_fetch_queries_prometheus(ctx):
    def reply(request):
        q = request.url.params["query"]
        if q.startswith("ALERTS"):
            return httpx.Response(200, json={"data": {"result": [alert("ZpoolNotOnline")]}})
        return httpx.Response(200, json={"data": {"result": []}})

    respx.get(url__startswith=ctx.settings.prometheus_url + "/api/v1/query").mock(side_effect=reply)
    data = await StatusSection().fetch(ctx)
    assert data["verdict"] == "1 alert firing"


@respx.mock
async def test_prometheus_down_raises(ctx):
    respx.get(url__startswith=ctx.settings.prometheus_url).mock(return_value=httpx.Response(503))
    with pytest.raises(httpx.HTTPStatusError):
        await StatusSection().fetch(ctx)


@pytest.mark.parametrize(
    "body",
    [
        {"status": "error", "errorType": "bad_data", "error": "boom"},
        {"status": "success"},
        {"data": {}},
        {"data": {"result": "nope"}},
        [],
    ],
)
@respx.mock
async def test_error_body_raises(ctx, body):
    respx.get(url__startswith=ctx.settings.prometheus_url).mock(
        return_value=httpx.Response(200, json=body)
    )
    with pytest.raises(RuntimeError, match="Prometheus query failed") as exc:
        await StatusSection().fetch(ctx)
    assert ctx.settings.prometheus_url not in str(exc.value)


@respx.mock
async def test_non_json_body_raises(ctx):
    respx.get(url__startswith=ctx.settings.prometheus_url).mock(
        return_value=httpx.Response(200, text="<html>")
    )
    with pytest.raises(RuntimeError, match="Prometheus query failed"):
        await StatusSection().fetch(ctx)


def test_registered():
    assert isinstance(REGISTRY["status"], StatusSection)

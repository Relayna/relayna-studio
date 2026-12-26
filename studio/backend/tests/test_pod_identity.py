"""Run production selectors in Prometheus (put promtool 3.5.0 on PATH)."""

import itertools
import json
import shutil
import subprocess

import httpx
import pytest
from fastapi.testclient import TestClient
from relayna_studio import PrometheusMetricsProvider, StudioMetricGroup, StudioMetricsQuery, create_studio_app
from test_studio_metrics import FakeRedis, TrackingAsyncClient, install_service, make_metrics_config, make_record

A = "aaaaaaaa-1111-2222-3333-444444444444"
B = "bbbbbbbb-1111-2222-3333-444444444444"


def test_pod_route_does_not_guess_current_uid_from_phase_or_vector_order(monkeypatch):
    monkeypatch.setattr("relayna_studio.app.Redis", FakeRedis)
    rows = [
        {"metric": {"namespace": "prod", "pod": "aggr-0", "uid": uid, "phase": phase, "job": job}, "value": [300, "1"]}
        for uid, phase, job in [(A, "Succeeded", "one"), (B, "Running", "one"), (B, "Running", "two")]
    ]

    data = {"resultType": "vector", "result": []}

    def handler(request):
        return httpx.Response(200, json={"status": "success", "data": data})

    app = create_studio_app(
        redis_url="redis://studio-test/0",
        pull_sync_interval_seconds=None,
        federation_client_factory=lambda timeout: TrackingAsyncClient(
            transport=httpx.MockTransport(handler), timeout=timeout
        ),
    )
    with TestClient(app) as client:
        install_service(app, make_record(metrics_config=make_metrics_config()))
        for vector in itertools.permutations(rows):
            data["result"] = vector
            result = client.get("/studio/services/payments-api/pods").json()
            assert result["pods"] == [{"name": "aggr-0", "namespace": "prod", "phase": None, "labels": {}}]
        for vector in itertools.permutations(rows[1:]):
            data["result"] = vector
            result = client.get("/studio/services/payments-api/pods").json()
            assert result["count"] == 1
            assert result["pods"][0]["labels"] == {k: v for k, v in rows[1]["metric"].items() if k != "job"}


@pytest.mark.skipif(not shutil.which("promtool"), reason="requires Prometheus promtool")
def test_generated_pod_queries(tmp_path):
    inputs = []
    checks = []
    provider = PrometheusMetricsProvider(http_client=TrackingAsyncClient(transport=httpx.MockTransport(lambda _: None)))

    def add(metric, pod, labels, values="1+0x5"):
        inputs.append({"series": f'{metric}{{namespace="prod",pod="{pod}",{labels}}}', "values": values})

    def owner(pod, uid, service, color, values="1+0x5", job="one"):
        add("kube_pod_labels", pod, f'uid="{uid}",label_service="{service}",label_color="{color}",job="{job}"', values)

    def memory(pod, value, labels=""):
        add("container_memory_working_set_bytes", pod, f'container="worker",image="app"{labels}', f"{value}+0x5")

    def check(service, expected, *, color=None, group="memory_usage", pod=None):
        selectors = {"service": service}
        if color:
            selectors["color"] = color
        config = make_metrics_config(service_selector_labels=selectors)
        expr = provider._build_query(
            service=make_record(metrics_config=config),
            config=config,
            query=StudioMetricsQuery(pod=pod),
            group=StudioMetricGroup(group),
        )
        labels = f'{{pod="{pod}"}}' if pod else "{}"
        samples = [] if expected is None else [{"labels": labels, "value": expected}]
        checks.append({"expr": expr, "eval_time": "5m", "exp_samples": samples})

    owner("aggr-0", A, "ocr", "blue")
    owner("aggr-0", B, "summary", "red")
    memory("aggr-0", 900, f',uid="{B}"')
    owner("aggr-1", "owned", "ocr", "blue")
    owner("aggr-1", "owned", "ocr", "blue", job="replica")
    memory("aggr-1", 100)
    check("ocr", 100)
    check("ocr", 100, color="blue")
    check("ocr", None, color="red")
    check("ocr", None, pod="aggr-0")

    # kube-state-metrics exposes readiness as the value of a per-container gauge.
    owner("ready", A, "ocr", "blue")
    add("kube_pod_container_status_ready", "ready", f'uid="{A}",container="worker"')
    add("kube_pod_container_status_ready", "aggr-1", 'uid="owned",container="worker"', "0+0x5")
    check("ocr", 1, group="readiness", pod="ready")
    check("ocr", 0, group="readiness", pod="aggr-1")
    check("summary", None, group="readiness", pod="ready")

    # Discovery uses the same ownership rules. A stale phase of a different UID
    # must not pick up the current owner's labels. Scrape replicas are harmless.
    add("kube_pod_status_phase", "aggr-0", f'uid="{B}",phase="Running"')
    add("kube_pod_status_phase", "aggr-1", f'uid="{A}",phase="Succeeded"')
    add("kube_pod_status_phase", "aggr-1", 'uid="owned",phase="Running"')
    config = make_metrics_config(service_selector_labels={"service": "ocr", "color": "blue"})
    checks.append(
        {
            "expr": provider._build_pod_list_query(config),
            "eval_time": "5m",
            "exp_samples": [
                {
                    "labels": (
                        '{namespace="prod",pod="aggr-1",uid="owned",phase="Running",'
                        'label_service="ocr",label_color="blue"}'
                    ),
                    "value": 1,
                }
            ],
        }
    )

    # Contradictory labels from different scrapes of even the same UID cannot
    # be combined into a match. A real conflict-suffixed label still works.
    owner("mixed", A, "blue-team", "blue")
    owner("mixed", A, "red-team", "red", job="replica")
    memory("mixed", 400, f',uid="{A}"')
    check("blue-team", None, color="red")
    add("kube_pod_labels", "renamed", f'uid="{A}",label_service_conflict1="alias",label_color="blue"')
    memory("renamed", 25, f',uid="{A}"')
    check("alias", 25, color="blue")

    for i in range(10):
        owner(f"worker-{i}", str(i), "nine" if i < 9 else "nine-other", "blue")
        memory(f"worker-{i}", 100)
    check("nine", 900, color="blue")
    owner("legacy", "", "legacy", "green")
    memory("legacy", 0)
    check("legacy", 0)
    add("container_cpu_usage_seconds_total", "legacy", 'container="worker",image="app"', "0+6x5")
    check("legacy", 0.1, group="cpu_usage")
    add("container_cpu_usage_seconds_total", "aggr-1", 'container="worker",image="app"', "0+6x5")
    check("ocr", 0.1, group="cpu_usage")
    # Only one owner was scraped. Multiple opaque container identities still
    # contradict a name-only attribution, even with a full window of labels.
    owner("opaque-ids", B, "opaque-ids", "red")
    for opaque_id in ("old", "new"):
        memory("opaque-ids", 100, f',id="{opaque_id}"')
        add(
            "container_cpu_usage_seconds_total",
            "opaque-ids",
            f'container="worker",image="app",id="{opaque_id}"',
            "0+6x5",
        )
    check("opaque-ids", None)
    check("opaque-ids", None, group="cpu_usage")

    # At 5m the old owner is stale, but rate still sees samples from minutes 1-3.
    for pod, old, new, expected in [
        ("enriched", f'uid="{A}"', f'uid="{B}"', 0.04),
        ("cgroupfs", f'id="/kubepods/pod{A}/old"', f'id="/kubepods/pod{B}/new"', 0.04),
        (
            "systemd",
            f'id="/kubepods-pod{A.replace("-", "_")}.slice/old.scope"',
            f'id="/kubepods-pod{B.replace("-", "_")}.slice/new.scope"',
            0.04,
        ),
        ("opaque", 'id="old"', 'id="new"', None),
    ]:
        owner(pod, A, "former", "blue", "1 1 1 1 stale _")
        owner(pod, B, "current", "red", "_ _ _ _ 1 1")
        for labels, values in [(old, "60 84 108 132 stale _"), (new, "_ _ _ _ 10 18")]:
            add("container_cpu_usage_seconds_total", pod, f'container="worker",image="app",{labels}', values)
        check("current", expected, group="cpu_usage", pod=pod)
        memory(pod, 900, "," + old)
        memory(pod, 100, "," + new)
        check("current", 100 if expected else None, pod=pod)
        add("kube_pod_container_resource_requests", pod, f'uid="{A}",container="worker",resource="cpu"')
        check("current", None, group="cpu_requests", pod=pod)

    owner("recent", B, "recent", "red", "_ _ _ _ 1 1")
    add("container_cpu_usage_seconds_total", "recent", 'container="worker",image="app"', "60 84 108 132 10 18")
    check("recent", None, group="cpu_usage")
    owner("foreign-uid", B, "unrelated", "red")
    memory("foreign-uid", 900, f',uid="{A}"')
    check("unrelated", None)

    fixture = tmp_path / "identity.yml"
    fixture.write_text(
        json.dumps(
            {"fuzzy_compare": True, "tests": [{"interval": "1m", "input_series": inputs, "promql_expr_test": checks}]}
        )
    )
    subprocess.run(["promtool", "test", "rules", str(fixture)], check=True)

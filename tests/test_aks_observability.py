import subprocess
from pathlib import Path

import pytest
import yaml

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/deploy-relayna-observability-aks.sh"
NAMESPACE = "test-observability"


@pytest.fixture(scope="module")
def manifests(tmp_path_factory):
    # Only the recording stub and cat are on PATH. Never invoke a real kubectl.
    directory = tmp_path_factory.mktemp("aks")
    (directory / "cat").symlink_to("/bin/cat")
    kubectl = directory / "kubectl"
    kubectl.write_text(
        """#!/bin/sh
case "$*" in
  "apply -f -") echo '---' >> "$OUTPUT"; cat >> "$OUTPUT" ;;
  "-n $NAMESPACE rollout status "*) ;;
  *) exit 1 ;;
esac
"""
    )
    kubectl.chmod(0o755)
    output = directory / "stack.yaml"
    subprocess.run(
        ["/bin/bash", SCRIPT],
        env={"PATH": str(directory), "OUTPUT": str(output), "NAMESPACE": NAMESPACE},
        check=True,
    )
    return {(obj["kind"], obj["metadata"]["name"]): obj for obj in yaml.safe_load_all(output.read_text())}


@pytest.mark.parametrize(
    ("kind", "name", "permissions"),
    [
        ("DaemonSet", "alloy", {"pods": {"get", "list", "watch"}, "pods/log": {"get"}}),
        ("Deployment", "kube-state-metrics", {"pods": {"list", "watch"}}),
        ("StatefulSet", "prometheus", {"pods": {"list", "watch"}, "nodes": {"list", "watch"}, "nodes/proxy": {"get"}}),
    ],
)
def test_only_required_permissions_are_bound(manifests, kind, name, permissions):
    workload = manifests[kind, name]
    account = workload["spec"]["template"]["spec"]["serviceAccountName"]
    assert account == name
    assert (
        workload["metadata"]["namespace"] == manifests["ServiceAccount", account]["metadata"]["namespace"] == NAMESPACE
    )
    subject = {"kind": "ServiceAccount", "name": account, "namespace": NAMESPACE}
    (binding,) = [
        obj
        for (resource, _), obj in manifests.items()
        if resource in {"ClusterRoleBinding", "RoleBinding"} and subject in obj["subjects"]
    ]
    assert binding["kind"] == "ClusterRoleBinding"
    assert binding["subjects"] == [subject]
    role = binding["roleRef"]
    rules = manifests[role["kind"], role["name"]]["rules"]
    assert all(rule["apiGroups"] == [""] for rule in rules)
    grants = {(resource, verb) for rule in rules for resource in rule["resources"] for verb in rule["verbs"]}
    assert grants == {(resource, verb) for resource, verbs in permissions.items() for verb in verbs}


def test_alloy_reads_only_local_pods_through_the_api(manifests):
    pod = manifests["DaemonSet", "alloy"]["spec"]["template"]["spec"]
    assert all("hostPath" not in volume for volume in pod["volumes"])
    env = {item["name"]: item for item in pod["containers"][0]["env"]}
    assert env["NODE_NAME"]["valueFrom"]["fieldRef"]["fieldPath"] == "spec.nodeName"
    config = " ".join(manifests["ConfigMap", "alloy-config"]["data"]["config.alloy"].split())
    assert 'field = "spec.nodeName=" + sys.env("NODE_NAME")' in config
    assert 'loki.source.kubernetes "pods"' in config
    assert "__path__" not in config
    assert "stage.cri" not in config
    assert 'stage.json { expressions = { level = "level", } }' in config
    assert 'stage.labels { values = { level = "level", } }' in config
    assert "targets = discovery.kubernetes.pods.targets" in config
    assert "targets = discovery.relabel.pod_logs.output" in config
    assert 'target_label = "service"' in config


def test_prometheus_scrapes_pod_selector_labels(manifests):
    pod = manifests["Deployment", "kube-state-metrics"]["spec"]["template"]["spec"]
    assert set(pod["containers"][0]["args"]) == {"--resources=pods", "--metric-labels-allowlist=pods=[service,app]"}
    config = yaml.safe_load(manifests["ConfigMap", "prometheus-config"]["data"]["prometheus.yml"])
    job = next(job for job in config["scrape_configs"] if job["job_name"] == "kube-state-metrics")
    assert job["static_configs"] == [{"targets": [f"kube-state-metrics.{NAMESPACE}.svc.cluster.local:8080"]}]

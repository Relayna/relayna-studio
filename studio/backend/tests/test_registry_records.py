"""Service registration and gateway export edge cases."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from relayna_studio.registry import (
    RedisServiceRegistryStore,
    ServiceRecord,
    ServiceRegistryService,
    create_service_registry_router,
    gateway_service_exports_from_records,
)
from test_studio_registry import FakeCapabilityFetcher, FakeRedis, make_capability_document, make_record


@pytest.fixture
def client():
    registry = ServiceRegistryService(
        store=RedisServiceRegistryStore(FakeRedis()),
        capability_fetcher=FakeCapabilityFetcher(make_capability_document()),
    )
    app = FastAPI()
    app.include_router(create_service_registry_router(service_registry=registry))
    with TestClient(app) as client:
        yield client


SERVICES = "/studio/services"
PAYMENTS = SERVICES + "/payments-api"
PAYLOAD = make_record().model_dump(mode="json")


def test_generated_gateway_names_cannot_take_literal_routes():
    ids = [
        "Payments API",
        "payments-api",
        "payments-api-682a1c47",
        "payments-api-682a1c47-2",
        "!!!",
        "service-e84c538e",
    ]
    records = [make_record(service_id=value) for value in ids]
    exports = gateway_service_exports_from_records(records)
    assert [item.studio_service_id for item in exports] == ids
    assert gateway_service_exports_from_records(records[::-1]) == exports[::-1]
    assert len({item.default_route_pattern for item in exports}) == len(ids)
    by_id = {item.studio_service_id: item.name for item in exports}
    for literal in (ids[2], ids[3], ids[5]):
        assert by_id[literal] == literal
    assert by_id["payments-api"].startswith("payments-api-682a1c47-")
    assert by_id["!!!"].startswith("service-e84c538e-")
    assert by_id["Payments API"] == "payments-api-27a5be46"


@pytest.mark.parametrize("field,limit", [("name", 255), ("environment", 128), ("auth_mode", 64)])
def test_registration_limits_apply_after_trimming_and_before_storage(client, field, limit):
    valid = "x" * limit
    invalid = {field: valid + "y"}
    assert client.post(SERVICES, json=PAYLOAD | invalid).status_code == 422
    assert client.post(SERVICES, json=PAYLOAD | {field: f"  {valid} "}).json()[field] == valid
    assert client.patch(PAYMENTS, json=invalid).status_code == 422
    assert client.get(PAYMENTS).json()[field] == valid
    assert client.patch(PAYMENTS, json={field: f" {valid.upper()} "}).json()[field] == valid.upper()
    # Legacy Redis records can still be read and corrected.
    assert ServiceRecord.model_validate(PAYLOAD | invalid).model_dump()[field] == invalid[field]


@pytest.mark.parametrize("field", ["log_config", "metrics_config", "trace_config"])
@pytest.mark.parametrize("url", [None, 123])
def test_provider_urls_must_be_strings(client, field, url):
    invalid = {field: {"base_url": url, "service_selector_labels": {"app": "orders"}, "namespace": "prod"}}
    assert client.post(SERVICES, json=PAYLOAD | invalid).status_code == 422
    assert client.post(SERVICES, json=PAYLOAD).status_code == 201
    response = client.patch(PAYMENTS, json=invalid)
    assert response.status_code == 422
    assert response.json()["detail"][0]["loc"] == ["body", field, "base_url"]
    assert client.get(PAYMENTS).json()[field] is None


def test_selector_restrictions_apply_in_order_only_to_metrics(client):
    config = {"base_url": "https://logs.svc.cluster.local", "service_selector_labels": {" task_id ": " value "}}
    response = client.post(SERVICES, json=PAYLOAD | {"log_config": config})
    assert response.json()["log_config"]["service_selector_labels"] == {"task_id": "value"}
    config["service_selector_labels"][""] = ""
    response = client.patch(PAYMENTS, json={"metrics_config": config | {"namespace": "prod"}})
    assert response.status_code == 422
    assert "high-cardinality selector label 'task_id'" in response.json()["detail"][0]["msg"]

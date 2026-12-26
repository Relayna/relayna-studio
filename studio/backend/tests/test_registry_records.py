"""Service registration and gateway export edge cases."""

from relayna_studio.registry import gateway_service_exports_from_records
from test_studio_registry import make_record


def test_generated_gateway_names_cannot_take_literal_routes():
    ids = ["Payments API", "payments-api", "payments-api-682a1c47", "payments-api-682a1c47-2", "!!!", "service-e84c538e"]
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

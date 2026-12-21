from httpx import AsyncClient

from app.models.base import FEVER_HOUSE_SCHEMAS
from tests.conftest import list_db_schemas


async def test_health_endpoint_ok(api_client: AsyncClient) -> None:
    resp = await api_client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["database"] == "ok"
    assert body["storage"] == "ok"


async def test_all_seven_fever_house_schemas_exist() -> None:
    schemas = await list_db_schemas()
    for expected in FEVER_HOUSE_SCHEMAS:
        assert expected in schemas, f"Missing Fever House schema: {expected}"

from uuid import uuid4

from app.core.storage import MemoryStorageAdapter, tenant_object_key


def test_storage_adapter_roundtrip_and_tenant_prefixing() -> None:
    storage = MemoryStorageAdapter()
    tid = uuid4()
    key = tenant_object_key(tid, "workbooks", "FundModel_Q4.xlsx")
    assert key == f"tenants/{tid}/workbooks/FundModel_Q4.xlsx"

    payload = b"excel-bytes-placeholder"
    stored_key = storage.put_bytes(key, payload, content_type="application/octet-stream")
    assert stored_key == key
    assert storage.get_bytes(key) == payload

    storage.delete(key)
    assert storage.ping() is True

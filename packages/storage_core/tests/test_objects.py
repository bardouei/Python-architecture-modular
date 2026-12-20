from io import BytesIO

import boto3
import pytest
from botocore.stub import Stubber
from storage_core import LocalObjects, NotFound, S3Objects, StorageError


async def test_local_objects(tmp_path):
    store = LocalObjects(tmp_path, max_bytes=5)
    for key in ["../key", "/etc", "a//b", "a\\b"]:
        with pytest.raises(ValueError):
            await store.put(key, b"")
    await store.put("scans/a", b"old")
    with pytest.raises(StorageError):
        await store.put("scans/a", b"longer")
    assert await store.get("scans/a") == b"old"
    await store.put("scans/a", b"new")
    assert await store.get("scans/a") == b"new"
    await store.delete("scans/a")
    await store.delete("scans/a")
    with pytest.raises(NotFound):
        await store.get("scans/a")


async def test_s3_request_contract():
    s3 = boto3.client(
        "s3", region_name="us-east-1", aws_access_key_id="fixture", aws_secret_access_key="fixture"
    )
    store = S3Objects(s3, "example-bucket", prefix="test/", max_bytes=5)
    expected = {"Bucket": "example-bucket", "Key": "test/scans/a"}
    body = BytesIO(b"data")
    with Stubber(s3) as stub:
        stub.add_response("put_object", {}, dict(expected, Body=b"data"))
        stub.add_response("get_object", {"Body": body}, expected)
        stub.add_response("delete_object", {}, expected)
        stub.add_client_error(
            "get_object", service_error_code="NoSuchKey", expected_params=expected
        )
        await store.put("scans/a", b"data")
        assert await store.get("scans/a") == b"data" and body.closed
        await store.delete("scans/a")
        with pytest.raises(NotFound):
            await store.get("scans/a")
        stub.assert_no_pending_responses()
    s3.close()


async def test_store_config_and_service_error(tmp_path):
    from botocore.exceptions import ClientError

    with pytest.raises(ValueError):
        LocalObjects(tmp_path, max_bytes=0)
    with pytest.raises(ValueError):
        S3Objects(None, "test", max_bytes=0)
    s3 = boto3.client(
        "s3", region_name="us-east-1", aws_access_key_id="fixture", aws_secret_access_key="fixture"
    )
    with Stubber(s3) as stub:
        stub.add_client_error("get_object", service_error_code="AccessDenied")
        with pytest.raises(ClientError):
            await S3Objects(s3, "demo").get("key")
    s3.close()

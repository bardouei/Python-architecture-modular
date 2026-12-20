"""A bounded import of floor metadata from one operator-configured source."""

import asyncio

import httpx
from api_core import APIError
from app_dependencies import current
from network_core import NetworkError, NetworkRequest
from pydantic import BaseModel, Field, ValidationError

from .catalog import Catalog
from .config import Source
from .models import Identifier, ImportResult, Name, NewFloor


async def check_size(response: httpx.Response) -> None:
    """Require a bounded, uncompressed export before HTTPClient buffers its body."""
    length = response.headers.get("content-length", "")
    if (
        response.headers.get("content-encoding", "identity") != "identity"
        or "transfer-encoding" in response.headers
        or not length.isdecimal()
        or len(length) > 8
        or int(length) > 1024 * 1024
    ):
        raise NetworkError("Expected a bounded uncompressed snapshot")


class Organization(BaseModel):
    id: Identifier
    name: Name


class Snapshot(BaseModel):
    organization: Organization
    floors: list[NewFloor] = Field(max_length=500)


async def pull(catalog: Catalog, source: Source | None) -> ImportResult:
    if source is None or catalog.tenant != source.tenant:
        raise APIError(503, "source_disabled", "No import source for this organization.")
    request = NetworkRequest(
        "/api/v1/snapshot",
        headers={"Accept-Encoding": "identity", "Authorization": f"Bearer {source.token}"},
    )
    try:
        async with asyncio.timeout(12):
            response = await current().network.send(request)
        if response.status_code != 200 or len(response.data) > 1024 * 1024:
            raise NetworkError("Invalid snapshot response")
        snapshot = Snapshot.model_validate_json(response.data, strict=True)
        if snapshot.organization.id != catalog.tenant or len(
            {f.id for f in snapshot.floors}
        ) != len(snapshot.floors):
            raise NetworkError("Unexpected organization or duplicate floor")
    except (TimeoutError, NetworkError, ValidationError):
        raise APIError(502, "source_error", "Could not read the upstream catalog.") from None
    return await catalog.import_floors(snapshot.floors)

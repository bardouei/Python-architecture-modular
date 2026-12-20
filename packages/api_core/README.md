# APICore

Install `modular-api-core` with its local dependencies. This package provides a FastAPI factory, major-version routers, typed responses, paging and optional authentication routes.

```python
from typing import Annotated
from fastapi import Depends
from api_core import create_app, versioned_router, Envelope, Page, Pagination, pagination

app = create_app("Catalog")
router = versioned_router(1, prefix="/items")


@router.get("")
async def items(params: Annotated[Pagination, Depends(pagination)]) -> Envelope[Page[str]]:
    return Envelope(data=params.slice(["first", "second"]))


app.include_router(router)
assert "/api/v1/items" in app.openapi()["paths"]
```

For large collections, use `params.offset` and `params.size` in the query, then return `params.result(rows, total=count)`. Pages start at 1 and size is limited to 100. Use APIError for public domain failures. Errors contain a stable code, message, optional field names and a request ID. Validation responses omit submitted values. Request middleware emits X-Request-ID and traceparent headers. Incoming trace parents are ignored unless trust_trace is enabled.

## Authentication

Include `auth_router(sessions, accounts)` for JSON login, refresh and logout under `/api/v1/auth`. Use `require_session` with FastAPI Depends on every protected endpoint. Add a policy, permission and tenant_path to enforce access at a tenant route. See the secure_catalog example for a complete in-process run. Mounting the auth router alone does not restrict unrelated routes.

Login and refresh share a per-peer throttle of 20 attempts per 60 seconds by default. Configure trusted proxies at the server boundary. Use an injected Throttle with shared state if multiple workers must enforce one limit. The built-in limiter bounds tracked peers and rejects new peers at capacity. The host owns TLS, request size limits, CORS, deployment secrets and provider configuration.

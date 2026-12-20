"""Reusable FastAPI boundaries with explicit versioning and access control."""

from .application import RequestContext, create_app, versioned_router
from .contracts import APIError, Envelope, ErrorDetail, ErrorResponse, Page, Pagination, pagination
from .limits import SlidingWindow, Throttle
from .security import TokenResponse, auth_router, require_session

__all__ = [
    "SlidingWindow",
    "Throttle",
    "APIError",
    "Envelope",
    "ErrorDetail",
    "ErrorResponse",
    "Page",
    "Pagination",
    "pagination",
    "RequestContext",
    "create_app",
    "versioned_router",
    "auth_router",
    "require_session",
    "TokenResponse",
]

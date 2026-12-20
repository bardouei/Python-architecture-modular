"""Configuration for a single deployment and its optional read-only upstream."""

import os
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from base_core import AppEnvironment, ConfigurationError

IDENTIFIER = r"^[A-Za-z0-9][A-Za-z0-9_-]{0,95}$"


def database_url() -> str:
    value = os.getenv("CATALOG_DATABASE_URL")
    if not value:
        raise ConfigurationError("Set CATALOG_DATABASE_URL to a dedicated database.")
    return value


@dataclass(frozen=True)
class Source:
    origin: str
    tenant: str
    token: str = field(repr=False)

    def __post_init__(self) -> None:
        url = urlsplit(self.origin)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.query
            or url.fragment
            or url.path not in ("", "/")
            or not re.fullmatch(IDENTIFIER, self.tenant)
            or not re.fullmatch(r"[!-~]{1,4096}", self.token)
        ):
            raise ConfigurationError("Provide an HTTPS origin, tenant and bearer token.")


@dataclass(frozen=True)
class Config:
    url: str = field(repr=False)
    key: bytes = field(repr=False)
    environment: AppEnvironment = AppEnvironment.DEVELOPMENT
    source: Source | None = None

    def __post_init__(self) -> None:
        if len(self.key) != 32:
            raise ConfigurationError("Set CATALOG_SIGNING_KEY to 32 random bytes in hex.")

    @classmethod
    def load(cls) -> "Config":
        try:
            key = bytes.fromhex(os.getenv("CATALOG_SIGNING_KEY", ""))
        except ValueError:
            raise ConfigurationError("CATALOG_SIGNING_KEY must use hex encoding.") from None
        origin = os.getenv("CATALOG_SOURCE_ORIGIN", "")
        tenant = os.getenv("CATALOG_SOURCE_TENANT", "")
        token = os.getenv("CATALOG_SOURCE_TOKEN", "")
        source = Source(origin, tenant, token) if origin or tenant or token else None
        return cls(database_url(), key, AppEnvironment.from_env(), source)

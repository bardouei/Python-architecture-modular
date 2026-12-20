"""Portable value objects and contracts. No persistence or transport imports."""

import unicodedata
from dataclasses import dataclass
from typing import Protocol


class DomainError(ValueError):
    pass


class InvalidEmail(DomainError):
    pass


class UserNotFound(DomainError):
    pass


@dataclass(frozen=True, slots=True)
class Email:
    value: str

    def __post_init__(self) -> None:
        normalized = self.value.strip().lower()
        local, _, domain = normalized.partition("@")
        labels = domain.split(".")
        if (
            not local
            or local.startswith(".")
            or local.endswith(".")
            or ".." in local
            or any(c.isspace() or unicodedata.category(c) in {"Cc", "Cf"} for c in normalized)
            or len(labels) < 2
            or any(
                not part
                or part.startswith("-")
                or part.endswith("-")
                or any(not (c.isalnum() or c == "-") for c in part)
                for part in labels
            )
        ):
            raise InvalidEmail("Invalid email address")
        object.__setattr__(self, "value", normalized)

    @classmethod
    def from_dict(cls, data: object) -> "Email":
        if not isinstance(data, dict) or not isinstance(data.get("value"), str):
            raise InvalidEmail("Expected an email object with a string value")
        return cls(data["value"])


@dataclass(frozen=True, slots=True)
class User:
    id: str
    name: str
    email: Email

    @classmethod
    def from_dict(cls, data: object) -> "User":
        if (
            not isinstance(data, dict)
            or not isinstance(data.get("name"), str)
            or not isinstance(data.get("id"), str)
        ):
            raise DomainError("Invalid user record")
        return cls(data["id"], data["name"], Email.from_dict(data.get("email")))


@dataclass(frozen=True, slots=True)
class EntityPost:
    id: int
    title: str
    body: str


class UserRepository(Protocol):
    async def get_user(self, user_id: str) -> User:
        """Return the user or raise UserNotFound."""
        ...


class GetUserUseCase(Protocol):
    async def execute(self, user_id: str) -> User: ...


@dataclass(frozen=True, slots=True)
class GetUserUseCaseImpl:
    repository: UserRepository

    async def execute(self, user_id: str) -> User:
        if not user_id.strip():
            raise DomainError("A user identifier is required")
        return await self.repository.get_user(user_id)


class EntityRepository[K, T](Protocol):
    async def get(self, key: K) -> T: ...
    async def save(self, key: K, value: T) -> None: ...
    async def delete(self, key: K) -> None: ...


class UseCase[Input, Output](Protocol):
    async def execute(self, value: Input) -> Output: ...

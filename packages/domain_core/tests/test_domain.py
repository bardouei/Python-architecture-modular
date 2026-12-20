from dataclasses import asdict
from unittest.mock import AsyncMock

import pytest
from domain_core import (
    DomainError,
    Email,
    GetUserUseCaseImpl,
    InvalidEmail,
    User,
    UserNotFound,
    UserRepository,
)


@pytest.mark.parametrize(
    "value",
    [
        "",
        "a",
        " a@b",
        "a @b.c",
        ".a@b.c",
        "x.@d.e",
        "a@b..c",
        "a@b-.com",
        "a@@b.c",
        "a..a@b.c",
        "a\x00@b.c",
        "a@bad_.org",
    ],
)
def test_email(value):
    with pytest.raises(InvalidEmail):
        User.from_dict({"id": "1", "name": "Ali", "email": {"value": value}})


async def test_user():
    user = User("1", "Sample User", Email("  USER@Example.Com "))
    assert user.email.value == "user@example.com"
    assert User.from_dict(asdict(user)) == user
    repo = AsyncMock(spec=UserRepository)
    repo.get_user.return_value = user
    use_case = GetUserUseCaseImpl(repo)
    with pytest.raises(DomainError):
        await use_case.execute("  ")
    repo.get_user.assert_not_awaited()
    assert await use_case.execute(" 1 ") == user
    repo.get_user.assert_awaited_once_with(" 1 ")
    repo.get_user.side_effect = UserNotFound()
    with pytest.raises(UserNotFound):
        await use_case.execute("2")


def test_malformed_nested_records():
    with pytest.raises(InvalidEmail):
        User.from_dict({"id": "42", "name": "Example", "email": "a@b.c"})
    with pytest.raises(DomainError):
        User.from_dict({"email": {"value": "a@b.c"}})

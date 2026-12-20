"""Adapters that bind the portable DomainCore contracts to StorageCore."""

from dataclasses import asdict

from domain_core import EntityPost, User, UserNotFound
from storage_core import Codec, Repository, UnitOfWork


class StoredUsers:
    def __init__(self, unit: UnitOfWork):
        self._rows = unit.repository("users", Codec[User](asdict, User.from_dict))

    async def get_user(self, user_id: str) -> User:
        value = await self._rows.find(user_id)
        if value is None:
            raise UserNotFound("User not found")
        return value

    async def save(self, user: User) -> None:
        await self._rows.save(user.id, user)

    async def delete(self, user_id: str) -> None:
        await self._rows.delete(user_id)


class StoredPosts:
    def __init__(self, unit: UnitOfWork):
        self._rows: Repository[EntityPost] = unit.repository(
            "posts", Codec(asdict, lambda row: EntityPost(**row))
        )

    async def get(self, post_id: int) -> EntityPost:
        return await self._rows.get(str(post_id))

    async def save(self, post: EntityPost) -> None:
        await self._rows.save(str(post.id), post)

    async def delete(self, post_id: int) -> None:
        await self._rows.delete(str(post_id))

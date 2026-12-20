"""Typed response and pagination contracts."""

from collections.abc import Sequence
from typing import Annotated

from fastapi import Query
from pydantic import BaseModel, Field


class Envelope[T](BaseModel):
    data: T


class ErrorDetail(BaseModel):
    code: str
    message: str
    fields: list[str] = Field(default_factory=list)


class ErrorResponse(BaseModel):
    error: ErrorDetail
    request_id: str


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str):
        if not 400 <= status <= 599:
            raise ValueError("An error requires a 4xx or 5xx status")
        self.status = status
        self.code = code
        super().__init__(message)


class Page[T](BaseModel):
    items: list[T]
    page: int
    size: int
    total: int
    pages: int


class Pagination(BaseModel):
    page: int = Field(1, ge=1, le=1_000_000)
    size: int = Field(20, ge=1, le=100)

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.size

    def result[T](self, rows: Sequence[T], *, total: int) -> Page[T]:
        if total < 0 or len(rows) > self.size or (rows and self.offset + len(rows) > total):
            raise ValueError("Inconsistent page results")
        return Page(
            items=list(rows),
            page=self.page,
            size=self.size,
            total=total,
            pages=(total + self.size - 1) // self.size,
        )

    def slice[T](self, items: Sequence[T]) -> Page[T]:
        return self.result(items[self.offset : self.offset + self.size], total=len(items))


def pagination(
    page: Annotated[int, Query(ge=1, le=1_000_000)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Pagination:
    return Pagination(page=page, size=size)

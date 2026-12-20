"""Validated wire representations. Geometry is measured in metres."""

from typing import Annotated, Literal

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    computed_field,
    model_validator,
)

from floor_catalog.geometry import Floor, FloorScan, Footprint, ScanPoint, Segment

from .config import IDENTIFIER

Identifier = Annotated[str, StringConstraints(pattern=IDENTIFIER)]
Name = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, min_length=1, max_length=128, pattern=r"^[^\x00-\x1f]+$"
    ),
]
Location = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=128, pattern=r"^[^\x00-\x1f]*$")
]
Version = Annotated[int, Field(ge=1, le=2_147_483_646, strict=True)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class NewFloor(Input):
    id: Identifier
    name: Name
    location: Location = ""


class Change(Input):
    version: Version


class EditFloor(Change):
    name: Name
    location: Location


class FloorView(BaseModel):
    id: str
    name: str
    location: str
    version: int
    latest: int
    published: int | None
    archived: bool

    @computed_field
    def label(self) -> str:
        return Floor(self.id, self.name, self.location).label


class Point(Input):
    x: float = Field(strict=True, ge=-499.5, le=499.5)
    y: float = Field(strict=True, ge=-499.5, le=499.5)

    def point(self) -> ScanPoint:
        return ScanPoint(self.x, self.y)


class Line(Input):
    kind: Literal["wall", "door", "window", "opening"]
    start: Point
    end: Point


class Geometry(Input):
    segments: list[Line] = Field(min_length=1, max_length=256)
    objects: list[Annotated[list[Point], Field(min_length=4, max_length=4)]] = Field(
        default_factory=list, max_length=128
    )
    floors: list[Annotated[list[Point], Field(min_length=3, max_length=256)]] = Field(
        default_factory=list, max_length=32
    )

    @model_validator(mode="after")
    def check_geometry(self) -> "Geometry":
        FloorScan(
            segments=tuple(Segment(s.kind, s.start.point(), s.end.point()) for s in self.segments),
            objects=tuple(Footprint(tuple(p.point() for p in corners)) for corners in self.objects),
            floors=tuple(tuple(p.point() for p in outline) for outline in self.floors),
        )
        return self


class Draft(Change):
    geometry: Geometry


class Revision(BaseModel):
    revision: int
    created_by: str
    created_at: int
    published_by: str | None
    published_at: int | None


class Plan(Revision):
    geometry: Geometry


class ImportResult(BaseModel):
    inserted: int
    skipped: int

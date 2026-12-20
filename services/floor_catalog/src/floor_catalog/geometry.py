"""Optional floor geometry in metres for static plan previews only."""

from collections import deque
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from math import cos, floor, hypot, pi, sin
from typing import Literal
from unicodedata import normalize
from uuid import UUID, uuid4

from domain_core import DomainError


@dataclass(frozen=True, slots=True)
class ScanPoint:
    x: float
    y: float


type Polygon = tuple[ScanPoint, ...]
type Edge = tuple[ScanPoint, ScanPoint]


@dataclass(frozen=True, slots=True)
class Bounds:
    min: ScanPoint
    max: ScanPoint

    def contains(self, p: ScanPoint) -> bool:
        return self.min.x <= p.x <= self.max.x and self.min.y <= p.y <= self.max.y


@dataclass(frozen=True, slots=True)
class Segment:
    kind: Literal["wall", "window", "door", "opening"]
    start: ScanPoint
    end: ScanPoint


@dataclass(frozen=True, slots=True)
class Footprint:
    corners: Polygon
    identifier: UUID | None = None
    category: str | None = None
    height: float | None = None


def _edges(poly: Polygon) -> Iterator[Edge]:
    return zip(poly, poly[1:] + poly[:1], strict=True)


def _inside(p: ScanPoint, poly: Polygon) -> bool:
    hit = False
    for a, b in _edges(poly):
        if (a.y > p.y) != (b.y > p.y) and p.x < a.x + (b.x - a.x) * (p.y - a.y) / (b.y - a.y):
            hit = not hit
    return hit


def _close(p: ScanPoint, edge: Edge, r: float) -> bool:
    a, b = edge
    dx, dy = b.x - a.x, b.y - a.y
    t = max(0, min(1, ((p.x - a.x) * dx + (p.y - a.y) * dy) / max(1e-12, dx * dx + dy * dy)))
    return (p.x - a.x - t * dx) ** 2 + (p.y - a.y - t * dy) ** 2 <= r * r


def _solid(line: Segment, doors: tuple[Edge, ...]) -> Iterator[Edge]:
    """Project aligned openings onto a wall and subtract their union."""
    a, b = line.start, line.end
    length = hypot(b.x - a.x, b.y - a.y)
    ux, uy = (b.x - a.x) / length, (b.y - a.y) / length

    def point(t: float) -> ScanPoint:
        return ScanPoint(a.x + t * ux, a.y + t * uy)

    gaps = []
    if line.kind == "wall":
        for door in doors:
            if all(abs((p.y - a.y) * ux - (p.x - a.x) * uy) <= 0.06 for p in door):
                offsets = [(p.x - a.x) * ux + (p.y - a.y) * uy for p in door]
                gaps.append((min(offsets), max(offsets)))
    cursor = 0.0
    for start, end in sorted(gaps):
        if end <= cursor or start >= length:
            continue
        if start > cursor:
            yield point(cursor), point(start)
        cursor = end
    if cursor < length:
        yield point(cursor), b


@dataclass(frozen=True, slots=True)
class FloorScan:
    segments: tuple[Segment, ...]
    objects: tuple[Footprint, ...] = ()
    floors: tuple[Polygon, ...] = ()
    capture_id: UUID = field(default_factory=uuid4)
    version: int = field(default=1, init=False)
    bounds: Bounds = field(init=False)
    measured_bounds: Bounds = field(init=False, repr=False)
    _lines: tuple[Edge, ...] = field(init=False, repr=False)
    _doors: tuple[Edge, ...] = field(init=False, repr=False)

    def __post_init__(self) -> None:
        if (
            len(self.segments) > 1000
            or not any(s.kind == "wall" for s in self.segments)
            or len(self.objects) > 500
            or any(len(o.corners) != 4 for o in self.objects)
            or len(self.floors) > 32
            or any(not 3 <= len(poly) <= 256 for poly in self.floors)
            or any(
                s.kind not in {"wall", "window", "door", "opening"}
                or hypot(s.end.x - s.start.x, s.end.y - s.start.y) < 0.01
                for s in self.segments
            )
        ):
            raise DomainError("Invalid floor geometry")
        points = [p for s in self.segments for p in (s.start, s.end)]
        points.extend(p for o in self.objects for p in o.corners)
        points.extend(p for poly in self.floors for p in poly)
        if not all(abs(p.x) <= 499.5 and abs(p.y) <= 499.5 for p in points):
            raise DomainError("Invalid floor coordinates")
        lo = ScanPoint(min(p.x for p in points), min(p.y for p in points))
        hi = ScanPoint(max(p.x for p in points), max(p.y for p in points))
        object.__setattr__(self, "measured_bounds", Bounds(lo, hi))
        object.__setattr__(
            self,
            "bounds",
            Bounds(ScanPoint(lo.x - 0.25, lo.y - 0.25), ScanPoint(hi.x + 0.25, hi.y + 0.25)),
        )
        doors = tuple((s.start, s.end) for s in self.segments if s.kind in {"door", "opening"})
        object.__setattr__(self, "_doors", doors)
        object.__setattr__(
            self,
            "_lines",
            tuple(
                edge
                for s in self.segments
                if s.kind in {"wall", "window"}
                for edge in _solid(s, doors)
            ),
        )

    def allows_navigation_point(
        self, p: ScanPoint, radius: float = 0.20, restricted: tuple[Footprint, ...] = ()
    ) -> bool:
        if not self.measured_bounds.contains(p) or not radius > 0:
            return False
        if any(_close(p, edge, radius) for edge in self._lines):
            return False
        for obj in self.objects + restricted:
            if _inside(p, obj.corners) or any(_close(p, e, radius) for e in _edges(obj.corners)):
                return False
        if not self.floors or any(
            _inside(p, poly) and not any(_close(p, e, radius) for e in _edges(poly))
            for poly in self.floors
        ):
            return True
        # A shared edge needs both an opening and floor support around the point.
        if len(self.floors) < 2 or not any(_close(p, e, radius) for e in self._doors):
            return False
        for i in range(16):
            q = ScanPoint(p.x + radius * cos(i * pi / 8), p.y + radius * sin(i * pi / 8))
            if not any(_inside(q, poly) for poly in self.floors):
                return False
        return True

    def routes(
        self,
        home: ScanPoint,
        targets: Sequence[ScanPoint],
        radius: float = 0.20,
        restricted: tuple[Footprint, ...] = (),
    ) -> list[list[ScanPoint]] | None:
        b = self.measured_bounds
        step = 0.10
        w, h = int((b.max.x - b.min.x) / step) + 1, int((b.max.y - b.min.y) / step) + 1
        cost = (
            len(self._lines)
            + len(self._doors)
            + 4 * (len(self.objects) + len(restricted))
            + sum(map(len, self.floors))
        )
        if not 0.2 <= radius <= 2 or w * h > 500000 or w * h * cost > 32000000:
            return None
        if not all(self.allows_navigation_point(p, radius, restricted) for p in (home, *targets)):
            return None

        def grid(p: ScanPoint) -> int:
            return min(w - 1, floor((p.x - b.min.x) / step + 0.5)) + w * min(
                h - 1, floor((p.y - b.min.y) / step + 0.5)
            )

        def point(i: int) -> ScanPoint:
            return ScanPoint(b.min.x + i % w * step, b.min.y + i // w * step)

        start = grid(home)
        margin = hypot(radius, step / 2)
        if not self.allows_navigation_point(point(start), margin, restricted):
            return None
        parents = [-1] * (w * h)
        parents[start] = start
        queue = deque([start])
        remaining = set(map(grid, targets))
        while queue and remaining:
            i = queue.popleft()
            remaining.discard(i)
            for j in (i - w, i + w, i - 1, i + 1):
                if (
                    not 0 <= j < w * h
                    or parents[j] != -1
                    or abs(i % w - j % w) + abs(i // w - j // w) != 1
                ):
                    continue
                if not self.allows_navigation_point(point(j), margin, restricted):
                    parents[j] = -2
                    continue
                parents[j] = i
                queue.append(j)
        if remaining:
            return None
        result = []
        for target in targets:
            path = [target]
            i = grid(target)
            while i != start:
                path.append(point(i))
                i = parents[i]
            result.append([home, point(start), *reversed(path)])
        return result


@dataclass(frozen=True, slots=True)
class Destination:
    name: str
    coordinate: ScanPoint


@dataclass(frozen=True, slots=True)
class Home(Destination):
    heading: float


@dataclass(frozen=True, slots=True)
class MapNavigation:
    home: Home
    destinations: tuple[Destination, ...]
    restricted: tuple[Footprint, ...] = ()
    clearance: float = 0.2

    def is_valid(self, scan: FloorScan) -> bool:
        names = [normalize("NFKC", place.name.strip()) for place in (self.home, *self.destinations)]
        return (
            1 <= len(self.destinations) <= 40
            and -180 <= self.home.heading <= 180
            and all(0 < len(name.encode("utf-16-le")) <= 160 for name in names)
            and len(set(map(str.casefold, names))) == len(names)
            and len(self.restricted) <= 32
            and all(
                len(zone.corners) == 4 and all(scan.bounds.contains(p) for p in zone.corners)
                for zone in self.restricted
            )
            and scan.routes(
                self.home.coordinate,
                [d.coordinate for d in self.destinations],
                self.clearance,
                self.restricted,
            )
            is not None
        )


@dataclass(frozen=True, slots=True)
class Organization:
    id: str
    name: str


@dataclass(frozen=True, slots=True)
class Floor:
    id: str
    name: str
    location: str

    @property
    def label(self) -> str:
        return f"{self.location} · {self.name}" if self.location else self.name


@dataclass(frozen=True, slots=True)
class CatalogSnapshot:
    organization: Organization
    floors: tuple[Floor, ...]

from dataclasses import replace

import pytest
from domain_core import DomainError
from floor_catalog.geometry import Destination, FloorScan, Footprint, Home, MapNavigation, Segment
from floor_catalog.geometry import ScanPoint as P


def box(x1, y1, x2, y2):
    return P(x1, y1), P(x2, y1), P(x2, y2), P(x1, y2)


def rooms(gap=1, seam=0):
    walls = (Segment("wall", P(2, 0), P(2, 4)),)
    if gap:
        walls += (Segment("door", P(2, 2 + gap / 2), P(2, 2 - gap / 2)),)
    return FloorScan(walls, floors=(box(0, 0, 2, 4), box(2 + seam, 0, 4, 4)))


def test_opening_and_obstacle():
    scan = FloorScan(
        (
            Segment("wall", P(0, 0), P(5, 0)),
            Segment("wall", P(5, 0), P(5, 3)),
            Segment("opening", P(3, 0), P(4, 0)),
        ),
        (Footprint(box(1.5, 1, 2.5, 2)),),
    )
    assert scan.allows_navigation_point(P(3.5, 0))
    assert not any(scan.allows_navigation_point(p) for p in (P(1, 0), P(2, 1.5), P(8, 1)))
    assert scan.bounds.min == P(-0.25, -0.25)
    with pytest.raises(DomainError):
        FloorScan(())
    with pytest.raises(DomainError):
        FloorScan((Segment("wall", P(2, 0), P(2, 0)),))
    with pytest.raises(DomainError):
        FloorScan((Segment("wall", P(2, 0), P(float("nan"), 1)),))
    assert FloorScan((Segment("wall", P(0, 0), P(100, 100)),)).routes(P(1, 4), [P(3, 5)]) is None


def test_door():
    scan = rooms(1.4)
    start, goal = P(1, 1), P(3, 1)
    assert scan.allows_navigation_point(P(2, 2))
    assert not scan.allows_navigation_point(P(2, 1))
    path = scan.routes(start, [goal])[0]
    assert path[0] == start and path[-1] == goal
    assert 1.5 <= next(p.y for p in path if p.x == 2) <= 2.5
    for other in (rooms(0), rooms(0.35), rooms(seam=0.4)):
        assert other.routes(start, [goal]) is None
    assert rooms().routes(start, [goal], radius=0.6) is None


def test_navigation_constraints():
    plan = MapNavigation(Home("Home", P(1, 2), 90), (Destination("Desk", P(3, 2)),))
    assert plan.is_valid(rooms())
    assert not replace(plan, destinations=(Destination(" ＨＯＭＥ ", P(3, 2)),)).is_valid(rooms())
    for zone in (box(-1, 0, 1, 1), box(1.8, 1, 2.2, 3), box(0, 0, 1, 1)[:3]):
        assert not replace(plan, restricted=(Footprint(zone),)).is_valid(rooms())


def test_overlapping_doors_and_unusable_anchors():
    scan = rooms()
    extra = Segment("door", P(2, 1.8), P(2, 2.2))
    combined = replace(scan, segments=(*scan.segments, extra))
    assert combined.allows_navigation_point(P(2, 2))
    assert combined.routes(P(2, 1), [P(3, 2)]) is None
    # A point just inside the polygon can still round to an unusable cell.
    assert combined.routes(P(0.21, 1), [P(1, 2)]) is None

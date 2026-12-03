from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole

MEASURE = 'bag_count'


def words(community_register_row, field, default=None):
    supplied = community_register_row.get(field, [] if default is None else default)
    return tuple(sorted({key(leg_clock_value, field) for leg_clock_value in many(supplied, field, 64)}))


@dataclass(frozen=True)
class RelayStopsEntry:
    leg_reference: str
    waypoint_title: str
    wayfinding_instructions: str
    source: str
    neighborhood: str
    leg_type: str
    exchange_markers: tuple[str, ...]
    volunteer_groups: tuple[str, ...]
    pickup_after: int
    arrives_before: int
    bag_capacity: int
    maximum_bags: float
    scheduled_leg_seconds: float
    route_reliability: float
    access_obstacles: tuple[str, ...]
    route_family: str

    @classmethod
    def read(cls, raw):
        community_register_row = as_object(raw, 'catalog entry')
        opens = whole(community_register_row.get('opens'), 'opens')
        closes = whole(community_register_row.get('closes'), 'closes')
        if closes <= opens:
            raise Problem('invalid_window', 'entry closes must be after opens')
        return cls(
            leg_reference=key(community_register_row.get('identifier'), 'identifier'), waypoint_title=key(community_register_row.get('title'), 'title', 240),
            wayfinding_instructions=key(community_register_row.get('detail'), 'detail', 3000), source=key(community_register_row.get('source'), 'source'),
            neighborhood=key(community_register_row.get('district'), 'district'), leg_type=key(community_register_row.get('category'), 'category'),
            exchange_markers=words(community_register_row, 'tags'), volunteer_groups=words(community_register_row, 'audience', ['public']),
            pickup_after=opens, arrives_before=closes, bag_capacity=whole(community_register_row.get('capacity'), 'capacity', 0, 1_000_000),
            maximum_bags=number(community_register_row.get(MEASURE), MEASURE), scheduled_leg_seconds=number(community_register_row.get('fallback'), 'fallback'),
            route_reliability=number(community_register_row.get('quality'), 'quality', 0.0, 1.0), access_obstacles=words(community_register_row, 'flags'),
            route_family=key(community_register_row.get('partner', community_register_row.get('source')), 'partner'),
        )

    @classmethod
    def from_snapshot(cls, community_register_row):
        return cls(**(community_register_row | {field: tuple(community_register_row[field]) for field in ('exchange_markers', 'volunteer_groups', 'access_obstacles')}))


@dataclass(frozen=True)
class RelayStopsChange:
    row: int
    leg_reference: str
    sequence: int
    entry: RelayStopsEntry | None

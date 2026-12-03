from dataclasses import dataclass

from ..storage import Problem, as_object, key, number, whole

LABEL = 'travel_seconds'
CURRENT = 's'
LEGACY = 'min'


@dataclass(frozen=True)
class TravelBridgeObservation:
    leg_reference: str
    sampled: int
    received: int
    schema: int
    unit: str
    value: float
    origin: str

    @classmethod
    def read(cls, raw):
        community_register_row = as_object(raw, 'observation')
        if community_register_row.get('field') != LABEL:
            raise Problem('unknown_feature', LABEL)
        sampled = whole(community_register_row.get('sampled'), 'sampled')
        received = whole(community_register_row.get('received'), 'received')
        if received < sampled:
            raise Problem('observation_clock_order', 'received before sampling')
        unit = key(community_register_row.get('unit'), 'unit')
        schema = whole(community_register_row.get('schema'), 'schema', 1, 100)
        leg_clock_value = number(community_register_row.get('value'), 'value')
        return cls(key(community_register_row.get('identifier'), 'identifier'), sampled, received,
                   schema, unit, leg_clock_value, key(community_register_row.get('origin'), 'origin'))

    @property
    def unique_key(self):
        return self.leg_reference, self.sampled, self.received, self.schema, self.origin


@dataclass(frozen=True)
class TravelBridgeFeature:
    value: float
    source: str
    age: int | None
    reason: str | None
    observations: tuple[tuple[str, int], ...] = ()

    def describe(self):
        return {'field': LABEL, 'value': self.value, 'unit': CURRENT, 'source': self.source,
                'age': self.age, 'reason': self.reason, 'observations': self.observations}

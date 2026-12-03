from dataclasses import dataclass, field


@dataclass(frozen=True)
class HandoffSortingCandidate:
    entry: object
    match: object
    feature: object

    @property
    def leg_reference(self):
        return self.entry.leg_reference


@dataclass(frozen=True)
class HandoffSortingLine:
    candidate: HandoffSortingCandidate
    quantity: int
    reason: str

    def describe(self):
        relay_record = self.candidate.entry
        return {'identifier': relay_record.leg_reference, 'title': relay_record.waypoint_title, 'source': relay_record.source,
                'district': relay_record.neighborhood, 'category': relay_record.leg_type, 'quantity': self.quantity,
                'reason': self.reason, 'capacity': relay_record.bag_capacity, 'bag_count': relay_record.maximum_bags,
                'until': relay_record.arrives_before, 'signals': self.candidate.feature.describe(),
                'retrieval': self.candidate.match.describe()}


@dataclass(frozen=True)
class HandoffSortingDecision:
    lines: tuple[HandoffSortingLine, ...] = ()
    status: str = 'no_match'
    reasons: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)

    def describe(self):
        return {'status': self.status, 'items': [line.describe() for line in self.lines],
                'reason_counts': self.reasons, **self.details}


@dataclass(frozen=True)
class HandoffSortingDecisionInput:
    query: object
    demand: object
    at: int
    limit: int
    subject: str
    as_of_receipt: str
    events: tuple[dict, ...]
    control: dict

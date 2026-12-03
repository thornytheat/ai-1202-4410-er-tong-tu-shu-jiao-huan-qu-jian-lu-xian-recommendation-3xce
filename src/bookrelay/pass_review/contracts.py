from dataclasses import dataclass

from ..storage import Problem, as_object, key, whole
from ..travel_bridge.contracts import TravelBridgeObservation

PROCEED = 'proceed'
SUSPEND = 'suspend'

#: 确认路线时写入 actions.kind 的业务种类。
ROUTE_CONFIRM_KIND = 'confirm_route'
ROUTE_CONFIRM_KINDS = ('confirm_route', 'route_confirm')

#: 裁决原因码，回执与确认拦截共用同一套结论。
REASON_NOT_TOUCHED = 'correction_not_on_issued_route'
REASON_STILL_FITS = 'corrected_route_still_meets_close'
REASON_PENDING = 'correction_not_yet_verifiable'
REASON_MISSES_CLOSE = 'corrected_travel_exceeds_station_close'
REASON_BOUNDARY = 'corrected_travel_at_close_boundary'


def _first(raw, names, default=None):
    for name in names:
        if name in raw and raw[name] is not None:
            return raw[name]
    return default


@dataclass(frozen=True)
class SegmentCorrection:
    """站点提交的一份路段读数更正信封。

    同一份文档以 ``correction_id`` 幂等；``raw_rows`` 与观测台账同构
    （identifier/field=travel_seconds/sampled/received/schema/unit/value/origin），
    也接受只给秒数的简化行。坏行由服务层逐行隔离到 ``rejected``。
    """

    correction_id: str
    effective_at: int | None
    reason: str | None
    raw_rows: tuple[dict, ...]

    @classmethod
    def read(cls, raw, now=None):
        document = as_object(raw, 'segment correction')
        correction_id = key(_first(document, ('correction_id', 'change_id', 'correction_key', 'id')),
                            'correction_id', 120)
        effective = _first(document, ('effective_at', 'effective', 'at'))
        effective_at = whole(effective, 'effective_at', high=9_007_199_254_740_991) if effective is not None else now
        reason = document.get('reason')
        if reason is not None:
            reason = key(reason, 'reason', 400)
        supplied_rows = _first(document, ('rows', 'readings', 'observations', 'corrections'), ())
        if not isinstance(supplied_rows, list):
            raise Problem('invalid_list', 'correction rows must be an array')
        return cls(correction_id, effective_at, reason, tuple(supplied_rows))

    @staticmethod
    def read_row(raw_row, default_clock):
        """把一行更正解析成与 TravelBridgeObservation 同构的普通字典。"""
        row = as_object(raw_row, 'correction row')
        if 'field' not in row:
            row = dict(row, field='travel_seconds')
        if row.get('field') != 'travel_seconds':
            raise Problem('unknown_feature', 'travel_seconds')
        identifier = key(row.get('identifier', row.get('leg_reference', row.get('id'))), 'identifier')
        value = row.get('value', row.get('seconds', row.get('travel_seconds')))
        unit = key(row.get('unit', 's'), 'unit') if row.get('unit') is not None else 's'
        schema = whole(row.get('schema', 2), 'schema', 1, 100)
        sampled = whole(row.get('sampled', default_clock), 'sampled')
        received = whole(row.get('received', default_clock), 'received')
        if received < sampled:
            raise Problem('observation_clock_order', 'received before sampling')
        origin = key(row.get('origin', 'station'), 'origin')
        # 走与在线观测完全相同的数值校验，拒绝 NaN/布尔/越界类型。
        parsed = TravelBridgeObservation.read({
            'identifier': identifier, 'field': 'travel_seconds', 'sampled': sampled,
            'received': received, 'schema': schema, 'unit': unit, 'value': value, 'origin': origin,
        })
        return {
            'leg_reference': parsed.leg_reference, 'sampled': parsed.sampled, 'received': parsed.received,
            'schema': parsed.schema, 'unit': parsed.unit, 'value': parsed.value, 'origin': parsed.origin,
        }

    def canonical(self, accepted_rows):
        return {'correction_id': self.correction_id, 'effective_at': self.effective_at,
                'reason': self.reason, 'rows': list(accepted_rows)}


@dataclass(frozen=True)
class RouteConfirmation:
    action_id: str
    request_id: str
    note: str | None

    @classmethod
    def read(cls, raw):
        document = as_object(raw, 'route confirmation')
        request_id = key(document.get('request_id'), 'request_id')
        supplied = document.get('action_id')
        action_id = key(supplied, 'action_id', 120) if supplied else f'confirm-route-{request_id}'
        note = key(document['note'], 'note', 400) if document.get('note') else None
        return cls(action_id, request_id, note)

"""凭单更正裁决。

裁决只读取已签发回执中冻结的原单约定（路线、关站时刻、签发时估时与依据），
叠加站点更正记录与当前仍可核实的路段观测，逐路线重算能否在关站前走完。

关键约束：
- 任何结果都不回写 receipts 表，旧单签发时的估时与信号依据保持原样；
- 结论对同一份输入是确定的，回读与路线确认共用 :func:`adjudicate`；
- 时间比较沿用签发阶段的半开约定 ``at + seconds < closes``，边界即赶不上。
"""

from types import SimpleNamespace

from ..travel_bridge.history import normalized
from .contracts import (PROCEED, SUSPEND, REASON_BOUNDARY, REASON_MISSES_CLOSE,
                        REASON_NOT_TOUCHED, REASON_PENDING, REASON_STILL_FITS)


def correction_index(correction_documents, now, settings):
    """按提交顺序叠加更正读数，后一份同路段更正覆盖前一份。

    返回三个集合：
    - ``index``：采样与交付双时钟都不晚于裁决时刻、且能按 schema/单位换算的
      “现在仍可核实”的更正读数；
    - ``ids``：台账中出现过的全部更正编号；
    - ``targeted``：所有更正文档（含尚未到时钟的）指向的路段。
    """
    index = {}
    targeted = set()
    ids = []
    for stored in correction_documents:
        document = stored['document']
        correction_id = document['correction_id']
        ids.append(correction_id)
        for row in document.get('rows', ()):
            targeted.add(row['leg_reference'])
            if row['received'] > now or row['sampled'] > now:
                continue
            observation = SimpleNamespace(**row)
            seconds = normalized(observation, settings)
            if seconds is None:
                continue
            index[row['leg_reference']] = {
                'seconds': seconds, 'correction_id': correction_id,
                'sampled': row['sampled'], 'received': row['received'], 'origin': row['origin'],
            }
    return index, tuple(dict.fromkeys(ids)), targeted


def pass_leg_nodes(receipt):
    """从回执的业务摘要取回每条已成行路线的 pickup/handoff 节点。"""
    paths = receipt.get('details', {}).get('allocation_notes', {}).get('handoff_path', {})
    nodes = {}
    for route, path in paths.items():
        legs = []
        for kind in ('pickup', 'handoff'):
            node = path.get(kind)
            if node and node.get('point'):
                legs.append((kind, node['point'], float(node.get('seconds', 0.0))))
        if legs:
            nodes[route] = legs
    if nodes:
        return nodes
    # 兜底：旧形态回执没有 handoff_path 时，按 pickup_routes 的类别配对。
    grouped = {}
    for line in receipt.get('pickup_routes', ()):  # type: ignore[union-attr]
        grouped.setdefault(line.get('category'), []).append(line['identifier'])
    fallback = []
    for kind in ('pickup', 'handoff'):
        for identifier in grouped.get(kind, ())[:1]:
            line = next(item for item in receipt['pickup_routes'] if item['identifier'] == identifier)
            fallback.append((kind, identifier, float(line.get('signals', {}).get('value', 0.0))))
    if fallback:
        nodes['route'] = fallback
    return nodes


def _issued_journey_seconds(receipt, route):
    for journey in receipt.get('details', {}).get('journeys', ()):
        if journey.get('route') == route:
            return float(journey.get('travel_seconds', 0.0))
    return None


def adjudicate(receipt, correction_documents, feature_map, now, settings, principal=None):
    """返回一份凭单的裁决视图。不修改 ``receipt``。"""
    lines = {line['identifier']: line for line in receipt.get('pickup_routes', ())}
    corrections, correction_ids, targeted = correction_index(correction_documents, now, settings)
    route_views = []
    affected_any = False
    pending_any = False

    for route, legs in sorted(pass_leg_nodes(receipt).items()):
        leg_ids = [identifier for _, identifier, _ in legs]
        affected = any(identifier in targeted for identifier in leg_ids)
        used_correction = any(identifier in corrections for identifier in leg_ids)
        pending = affected and not used_correction
        affected_any = affected_any or affected
        pending_any = pending_any or pending
        deadline = min(int(lines[identifier]['until']) for identifier in leg_ids
                       if identifier in lines and lines[identifier].get('until') is not None)
        leg_views = []
        revised_total = 0.0
        buffer_total = 0.0

        for kind, identifier, issued_seconds in legs:
            line = lines.get(identifier, {})
            issued_signals = line.get('signals', {}) or {}
            leg_view = {
                'kind': kind,
                'identifier': identifier,
                'issued_seconds': issued_seconds,
                'issued_basis': {
                    'value': issued_signals.get('value'),
                    'source': issued_signals.get('source'),
                    'reason': issued_signals.get('reason'),
                    'observations': issued_signals.get('observations', ()),
                },
            }
            correction = corrections.get(identifier)
            if correction is not None:
                # 站点更正读数是权威实测，直接替换该路段的重算值，不再叠加兜底缓冲。
                revised_seconds = correction['seconds']
                buffer_seconds = 0.0
                leg_view.update({
                    'seconds': revised_seconds,
                    'basis': 'station_correction',
                    'record_reason': None,
                    'buffer_seconds': buffer_seconds,
                    'correction_id': correction['correction_id'],
                    'correction_sampled': correction['sampled'],
                    'correction_origin': correction['origin'],
                })
            else:
                feature = feature_map.get(identifier)
                if feature is None:
                    revised_seconds = issued_seconds
                    record_reason = 'no_verifiable_record'
                    basis = 'frozen_receipt'
                    buffer_seconds = 0.0
                else:
                    revised_seconds = float(feature.value)
                    record_reason = feature.reason
                    basis = feature.source
                    buffer_seconds = float(settings['fallback_seconds']) if feature.reason is not None else 0.0
                    buffer_total += buffer_seconds
                leg_view.update({
                    'seconds': revised_seconds,
                    'basis': basis,
                    'record_reason': record_reason,
                    'buffer_seconds': buffer_seconds,
                })
            revised_total += revised_seconds + buffer_seconds
            leg_views.append(leg_view)

        issued_total = _issued_journey_seconds(receipt, route)
        if issued_total is None:
            issued_total = sum(item['issued_seconds'] + item.get('buffer_seconds', 0.0) for item in leg_views)
        revised_total = round(revised_total, 8)
        fits = now + revised_total < deadline
        issued_fits = receipt['as_of'] + issued_total < deadline
        if affected and not fits:
            reason_code = REASON_BOUNDARY if now + revised_total == deadline else REASON_MISSES_CLOSE
            state = 'misses_close'
        elif pending:
            reason_code = REASON_PENDING
            state = 'pending'
        elif affected:
            reason_code = REASON_STILL_FITS
            state = 'fit'
        else:
            reason_code = REASON_NOT_TOUCHED
            state = 'not_touched'
        route_views.append({
            'route': route,
            'affected': affected,
            'correction_used': used_correction,
            'correction_pending': pending,
            'state': state,
            'deadline': deadline,
            'legs': leg_views,
            'issued': {
                'departure_at': receipt['as_of'],
                'travel_seconds': round(float(issued_total), 8),
                'fits': issued_fits,
                'margin_seconds': round(deadline - receipt['as_of'] - float(issued_total), 8),
                'basis_locked': True,
            },
            'revised': {
                'departure_at': now,
                'travel_seconds': revised_total,
                'buffer_seconds': round(buffer_total, 8),
                'fits': fits,
                'margin_seconds': round(deadline - now - revised_total, 8),
                'reason_code': reason_code if affected else None,
            },
        })

    broken = [route for route in route_views if route['affected'] and not route['revised']['fits']]
    if broken:
        status = SUSPEND
        reason = REASON_BOUNDARY if any(r['revised']['margin_seconds'] == 0 for r in broken) else REASON_MISSES_CLOSE
        routes_text = '、'.join(r['route'] for r in broken)
        message = (f"更正后路线 {routes_text} 的路段估时已无法在站点关站（{broken[0]['deadline']}）前完成，"
                   '该凭单应停用，请勿照旧放行。')
    elif pending_any:
        status = PROCEED
        reason = REASON_PENDING
        message = '更正记录的采样或交付时刻尚未到裁决时刻，暂按当前仍可核实的路段记录裁决；原凭单估时与依据不变，这趟暂可照走。'
    elif affected_any:
        status = PROCEED
        reason = REASON_STILL_FITS
        message = '更正路段已重算，全程仍能在关站前到达，这趟可以按原凭单照走。'
    else:
        status = PROCEED
        reason = REASON_NOT_TOUCHED
        message = '本次更正不涉及该凭单的签发路线，按原单约定与原估时照走。'

    return {
        'request_id': receipt['request_id'],
        'subject': receipt.get('subject'),
        'reader': principal,
        'evaluated_at': now,
        'status': status,
        'verdict': status,
        'decision': status,
        'can_proceed': status != SUSPEND,
        'suspended': status == SUSPEND,
        'blocked': status == SUSPEND,
        'affected': affected_any,
        'reason': reason,
        'message': message,
        'correction_ids': list(correction_ids),
        'routes': route_views,
        'original_estimate_locked': True,
    }

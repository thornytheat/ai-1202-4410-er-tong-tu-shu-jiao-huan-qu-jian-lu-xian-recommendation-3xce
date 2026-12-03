"""M8 站点路段读数更正与已签发凭单的逐单裁决。

覆盖任务约定：
- 从取件入口回读已签发凭单，回执给出“这趟还能不能照走”的明确结论；
- 同一份更正并发重试只生效一回（台账主键 + 写事务串行）；
- 迟到更正不改写旧单签发时的估时与依据（回执快照原样保留）；
- 更正涉及已签发路线时逐凭单裁决，而非整批停用或无条件放行；
- 回读、HTTP 确认路线、feedback 确认种类都按同一结论处理。
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from bookrelay.desk import RelayDesk
from bookrelay.fixtures import load_scenario, load_settings, stage_initial
from bookrelay.server import ROOT_ROUTE, Service
from bookrelay.storage import Problem

T = 1_780_000_000


@contextmanager
def running(desk):
    with Service(('127.0.0.1', 0), desk, 'terminal-operator', {'staff': 'staff-roster-demo'}) as service:
        thread = threading.Thread(target=service.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:' + str(service.server_port)
        finally:
            service.shutdown()
            thread.join(timeout=2)


def ask(site, route, body=None, token=None):
    headers = {'Content-Type': 'application/json'}
    if token is not None:
        headers['Authorization'] = 'Bearer ' + token
    request = Request(site + route, data=json.dumps(body).encode() if body is not None else None,
                      headers=headers)
    try:
        with urlopen(request, timeout=8) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


def tight_entry(identifier, title, district, category, partner, closes):
    return {
        'operation': 'upsert', 'sequence': 1, 'identifier': identifier,
        'title': title, 'detail': '坡道与交接点测试说明', 'source': '登记点',
        'district': district, 'category': category, 'partner': partner,
        'tags': ['童书交换', '亲子阅读'], 'audience': ['public'],
        'opens': T - 1000, 'closes': closes, 'capacity': 5, 'bag_count': 2.0,
        'fallback': 420, 'quality': 0.9, 'flags': [],
    }


def tight_scenario():
    base = load_scenario()
    scenario = dict(base)
    scenario['catalog'] = {
        'draft': 'tight-register', 'expected_generation': 0,
        'changes': [
            tight_entry('a-pickup', 'A线童书取书箱', '北区', 'pickup', 'family-a', T + 600),
            tight_entry('a-handoff', 'A线交接架', '北区', 'handoff', 'family-a', T + 600),
            tight_entry('b-pickup', 'B线童书取书箱', '南区', 'pickup', 'family-b', T + 5000),
            tight_entry('b-handoff', 'B线交接架', '南区', 'handoff', 'family-b', T + 5000),
        ],
    }
    scenario['publication'] = {'draft': 'tight-register', 'effective_at': T - 1000}
    scenario['observations'] = {
        'expected_generation': 0, 'effective_at': T - 1000,
        'rows': [
            {'identifier': 'a-pickup', 'field': 'travel_seconds', 'sampled': T - 120,
             'received': T - 110, 'schema': 2, 'unit': 's', 'value': 120.0, 'origin': 'registered'},
            {'identifier': 'a-handoff', 'field': 'travel_seconds', 'sampled': T - 120,
             'received': T - 110, 'schema': 2, 'unit': 's', 'value': 180.0, 'origin': 'registered'},
            {'identifier': 'b-pickup', 'field': 'travel_seconds', 'sampled': T - 120,
             'received': T - 110, 'schema': 2, 'unit': 's', 'value': 100.0, 'origin': 'registered'},
            {'identifier': 'b-handoff', 'field': 'travel_seconds', 'sampled': T - 120,
             'received': T - 110, 'schema': 2, 'unit': 's', 'value': 100.0, 'origin': 'registered'},
        ],
    }
    scenario['policy'] = {'expected_generation': 0, 'effective_at': T - 1000, 'rules': []}
    return scenario


def correction_document(correction_id, identifier='a-pickup', value=480.0, *,
                        sampled=None, received=None, effective_at=T, origin='station'):
    return {
        'correction_id': correction_id, 'effective_at': effective_at,
        'reason': '站点更正路段读数',
        'rows': [{
            'identifier': identifier, 'field': 'travel_seconds',
            'sampled': T - 30 if sampled is None else sampled,
            'received': T - 20 if received is None else received,
            'schema': 2, 'unit': 's', 'value': value, 'origin': origin,
        }],
    }


class TestPassCorrectionAdjudication(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'correction.sqlite3'
        self.now = T
        self.desk = RelayDesk(self.path, load_settings(), lambda: self.now)
        self.scenario = tight_scenario()
        self.assertTrue(stage_initial(self.desk, self.scenario))
        self.pass_a = self.issue('pass-a', '北区')
        self.pass_b = self.issue('pass-b', '南区')

    def issue(self, request_id, district):
        query = dict(self.scenario['query'], request_id=request_id, subject='review-reader',
                     at=T, district=district)
        return self.desk.search(query, 'reader')

    def stored_receipt(self, request_id):
        with self.desk.ledger.transaction() as tx:
            row = tx.sql.execute('SELECT result FROM receipts WHERE principal=? AND request_id=?',
                                 ('reader', request_id)).fetchone()
        return row[0]

    def correction_count(self):
        with self.desk.ledger.transaction() as tx:
            return tx.sql.execute('SELECT COUNT(*) FROM corrections').fetchone()[0]

    def test_issue_tight_routes_are_valid_on_original_readings(self):
        self.assertEqual(self.pass_a['outcome'], 'relay_connected')
        self.assertEqual(self.pass_a['details']['journeys'][0]['travel_seconds'], 300.0)
        self.assertEqual({line['identifier'] for line in self.pass_a['pickup_routes']},
                         {'a-pickup', 'a-handoff'})
        self.assertEqual(self.pass_b['details']['journeys'][0]['travel_seconds'], 200.0)

    def test_correction_selectively_suspends_only_touched_broken_pass(self):
        before_a = self.stored_receipt('pass-a')
        applied = self.desk.manage('corrections', correction_document('corr-a-1', value=480.0))
        self.assertFalse(applied['duplicate'])
        self.assertEqual(applied['accepted'], 1)
        impact = applied['impact']
        self.assertEqual(impact['reviewed'], 2)
        self.assertEqual(impact['suspended_count'], 1)
        self.assertEqual(impact['suspended'][0]['request_id'], 'pass-a')
        self.assertEqual(impact['suspended'][0]['routes'], ['family-a'])

        review_a = self.desk.receipt('reader', 'pass-a')['trip_review']
        self.assertEqual(review_a['status'], 'suspend')
        self.assertFalse(review_a['can_proceed'])
        self.assertEqual(review_a['reason'], 'corrected_travel_exceeds_station_close')
        route_a = review_a['routes'][0]
        self.assertTrue(route_a['affected'])
        self.assertEqual(route_a['state'], 'misses_close')
        self.assertEqual(route_a['revised']['travel_seconds'], 660.0)
        self.assertEqual(route_a['revised']['margin_seconds'], -60.0)
        # 原单签发时的估时与依据仍在裁决视图中原样保留。
        self.assertEqual(route_a['issued']['travel_seconds'], 300.0)
        self.assertTrue(route_a['issued']['fits'])
        pickup_leg = next(leg for leg in route_a['legs'] if leg['identifier'] == 'a-pickup')
        self.assertEqual(pickup_leg['issued_seconds'], 120.0)
        self.assertEqual(pickup_leg['issued_basis']['value'], 120.0)
        self.assertEqual(pickup_leg['issued_basis']['observations'], [['registered', T - 120]])
        self.assertEqual(pickup_leg['seconds'], 480.0)
        self.assertEqual(pickup_leg['basis'], 'station_correction')

        review_b = self.desk.receipt('reader', 'pass-b')['trip_review']
        self.assertEqual(review_b['status'], 'proceed')
        self.assertTrue(review_b['can_proceed'])
        self.assertFalse(review_b['affected'])
        self.assertEqual(review_b['reason'], 'correction_not_on_issued_route')

        # 旧单存储快照一个字节都没有被更正改写。
        self.assertEqual(self.stored_receipt('pass-a'), before_a)
        self.assertEqual(self.pass_a['pickup_routes'][0]['signals']['value'], 120.0)

        # 回读与专用裁决入口结论一致。
        verdict = self.desk.trip_verdict('reader', 'pass-a')
        self.assertEqual(verdict['status'], 'suspend')
        self.assertEqual(self.desk.review_pass('reader', 'pass-a')['trip_review']['status'], 'suspend')

    def test_suspended_pass_cannot_be_confirmed_but_unaffected_can(self):
        self.desk.manage('corrections', correction_document('corr-a-1', value=480.0))
        with self.assertRaises(Problem) as blocked:
            self.desk.confirm_route('reader', {'request_id': 'pass-a', 'action_id': 'confirm-a'})
        self.assertEqual(blocked.exception.code, 'pass_suspended')
        self.assertEqual(blocked.exception.status, 409)
        with self.desk.ledger.transaction() as tx:
            self.assertIsNone(tx.action('reader', 'confirm-a'))

        ok = self.desk.confirm_route('reader', {'request_id': 'pass-b', 'action_id': 'confirm-b'})
        self.assertTrue(ok['confirmed'])
        self.assertFalse(ok['duplicate'])
        self.assertEqual(ok['kind'], 'confirm_route')
        self.assertEqual(ok['trip_review']['status'], 'proceed')
        retry = self.desk.confirm_route('reader', {'request_id': 'pass-b', 'action_id': 'confirm-b'})
        self.assertTrue(retry['duplicate'])
        with self.assertRaises(Problem) as conflict:
            self.desk.confirm_route('reader',
                                    {'request_id': 'pass-b', 'action_id': 'confirm-b', 'note': '改了备注'})
        self.assertEqual(conflict.exception.code, 'action_conflict')

    def test_confirmation_is_subject_scoped(self):
        with self.assertRaises(Problem) as missing:
            self.desk.confirm_route('other-reader', {'request_id': 'pass-a', 'action_id': 'x'})
        self.assertEqual(missing.exception.code, 'receipt_missing')

    def test_same_correction_sequential_retry_and_conflict(self):
        doc = correction_document('corr-retry', value=480.0)
        first = self.desk.manage('corrections', doc)
        self.assertFalse(first['duplicate'])
        second = self.desk.manage('corrections', doc)
        self.assertTrue(second['duplicate'])
        self.assertEqual(self.correction_count(), 1)
        different = correction_document('corr-retry', value=999.0)
        with self.assertRaises(Problem) as conflict:
            self.desk.manage('corrections', different)
        self.assertEqual(conflict.exception.code, 'correction_conflict')
        self.assertEqual(self.correction_count(), 1)

    def test_same_correction_concurrent_retries_take_effect_once(self):
        doc = correction_document('corr-concurrent', value=480.0)
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda _: self.desk.manage('corrections', doc), range(4)))
        self.assertTrue(all('correction_id' in reply for reply in replies))
        self.assertEqual(self.correction_count(), 1)
        # 并发结束后的重试仍是同一份更正，不产生第二条台账。
        repeat = self.desk.manage('corrections', doc)
        self.assertTrue(repeat['duplicate'])
        self.assertEqual(self.correction_count(), 1)

    def test_moderate_correction_still_proceeds_and_boundary_stops(self):
        self.desk.manage('corrections', correction_document('corr-fit', value=150.0))
        review = self.desk.trip_verdict('reader', 'pass-a')
        self.assertEqual(review['status'], 'proceed')
        self.assertEqual(review['reason'], 'corrected_route_still_meets_close')
        self.assertEqual(review['routes'][0]['revised']['travel_seconds'], 330.0)
        confirmed = self.desk.confirm_route('reader', {'request_id': 'pass-a', 'action_id': 'c-fit'})
        self.assertTrue(confirmed['confirmed'])

        # 恰好等于关站时刻按半开区间 [opens, closes) 处理：边界即赶不上。
        self.desk.manage('corrections', correction_document('corr-boundary', value=420.0))
        boundary = self.desk.trip_verdict('reader', 'pass-a')
        self.assertEqual(boundary['status'], 'suspend')
        self.assertEqual(boundary['reason'], 'corrected_travel_at_close_boundary')
        with self.assertRaises(Problem) as blocked:
            self.desk.confirm_route('reader', {'request_id': 'pass-a', 'action_id': 'c-boundary'})
        self.assertEqual(blocked.exception.code, 'pass_suspended')

    def test_late_or_future_correction_waits_for_verifiable_clock(self):
        doc = correction_document('corr-future', value=480.0, sampled=T + 100, received=T + 110)
        applied = self.desk.manage('corrections', doc)
        self.assertEqual(applied['pending_rows'], 1)
        self.assertEqual(applied['impact']['suspended_count'], 0)

        early = self.desk.receipt('reader', 'pass-a')['trip_review']
        self.assertEqual(early['status'], 'proceed')
        self.assertEqual(early['reason'], 'correction_not_yet_verifiable')
        self.assertTrue(early['routes'][0]['correction_pending'])

        self.now = T + 120
        late = self.desk.receipt('reader', 'pass-a')['trip_review']
        self.assertEqual(late['status'], 'suspend')
        self.assertEqual(late['reason'], 'corrected_travel_exceeds_station_close')
        self.assertEqual(late['routes'][0]['revised']['margin_seconds'], -180.0)

    def test_correction_on_unrelated_segment_does_not_touch_passes(self):
        self.desk.manage('corrections', correction_document('corr-foreign', identifier='relay-ghost', value=10.0))
        review_a = self.desk.trip_verdict('reader', 'pass-a')
        review_b = self.desk.trip_verdict('reader', 'pass-b')
        self.assertFalse(review_a['affected'])
        self.assertFalse(review_b['affected'])
        self.assertEqual(review_a['status'], 'proceed')
        self.assertEqual(review_b['status'], 'proceed')

    def test_newer_correction_recomputes_conclusion(self):
        self.desk.manage('corrections', correction_document('corr-high', value=480.0))
        self.assertEqual(self.desk.trip_verdict('reader', 'pass-a')['status'], 'suspend')
        self.desk.manage('corrections', correction_document('corr-low', value=150.0,
                                                           sampled=T - 10, received=T - 5))
        review = self.desk.trip_verdict('reader', 'pass-a')
        self.assertEqual(review['status'], 'proceed')
        self.assertEqual(review['routes'][0]['legs'][0]['correction_id'], 'corr-low')
        self.assertEqual(self.correction_count(), 2)

    def test_bad_correction_rows_are_isolated(self):
        doc = {'correction_id': 'corr-bad-rows', 'effective_at': T, 'rows': [
            correction_document('x')['rows'][0],
            {'identifier': 'a-pickup', 'field': 'travel_seconds', 'sampled': T,
             'received': T - 1, 'schema': 2, 'unit': 's', 'value': 10.0, 'origin': 'station'},
            {'identifier': 'a-pickup', 'field': 'unmapped_metric', 'sampled': T,
             'received': T, 'schema': 2, 'unit': 's', 'value': 1.0, 'origin': 'station'},
        ]}
        applied = self.desk.manage('corrections', doc)
        self.assertEqual(applied['accepted'], 1)
        self.assertEqual([row['reason'] for row in applied['rejected']],
                         ['observation_clock_order', 'unknown_feature'])
        # 合法那一行（480s）仍然生效并参与裁决，坏行被隔离不影响它。
        verdict = self.desk.trip_verdict('reader', 'pass-a')
        self.assertEqual(verdict['status'], 'suspend')
        pickup = next(route for route in verdict['routes'] if route['route'] == 'family-a')
        leg = next(leg for leg in pickup['legs'] if leg['identifier'] == 'a-pickup')
        self.assertEqual(leg['seconds'], 480.0)


class TestCorrectionHttpEntry(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'http.sqlite3'
        self.now = T
        self.desk = RelayDesk(self.path, load_settings(), lambda: self.now)
        self.scenario = tight_scenario()
        stage_initial(self.desk, self.scenario)
        qa = dict(self.scenario['query'], request_id='pass-a', subject='reader-1', at=T, district='北区')
        qb = dict(self.scenario['query'], request_id='pass-b', subject='reader-1', at=T, district='南区')
        self.desk.search(qa, 'reader')
        self.desk.search(qb, 'reader')

    def test_http_readback_confirm_passes_and_admin_idempotency(self):
        with running(self.desk) as site:
            status, routes = ask(site, '/routes')
            self.assertEqual(status, 200)
            self.assertIn('POST /api/admin/corrections', routes['routes'])
            self.assertIn('POST ' + ROOT_ROUTE + '/confirm', routes['routes'])
            self.assertIn('GET ' + ROOT_ROUTE + '/passes', routes['routes'])

            self.assertEqual(ask(site, '/api/admin/corrections',
                                  correction_document('corr-http', value=480.0))[0], 401)
            status, applied = ask(site, '/api/admin/corrections',
                                  correction_document('corr-http', value=480.0),
                                  token='terminal-operator')
            self.assertEqual(status, 200)
            self.assertEqual(applied['impact']['suspended_count'], 1)

            status, receipt_a = ask(site, ROOT_ROUTE + '/receipt?request_id=pass-a')
            self.assertEqual(status, 200)
            self.assertEqual(receipt_a['request_id'], 'pass-a')
            self.assertEqual(receipt_a['pickup_routes'][0]['signals']['value'], 120.0)
            self.assertEqual(receipt_a['trip_review']['status'], 'suspend')

            status, receipt_b = ask(site, ROOT_ROUTE + '/receipt?request_id=pass-b')
            self.assertEqual(status, 200)
            self.assertEqual(receipt_b['trip_review']['status'], 'proceed')

            status, listing = ask(site, ROOT_ROUTE + '/passes')
            self.assertEqual(status, 200)
            verdicts = {item['request_id']: item['trip_review']['status'] for item in listing}
            self.assertEqual(verdicts, {'pass-a': 'suspend', 'pass-b': 'proceed'})

            status, blocked = ask(site, ROOT_ROUTE + '/confirm',
                                  {'request_id': 'pass-a', 'action_id': 'http-confirm-a'})
            self.assertEqual(status, 409)
            self.assertEqual(blocked['error'], 'pass_suspended')

            status, confirmed = ask(site, ROOT_ROUTE + '/confirm',
                                    {'request_id': 'pass-b', 'action_id': 'http-confirm-b'})
            self.assertEqual(status, 200)
            self.assertTrue(confirmed['confirmed'])

            # 既有 feedback 通道的路线确认种类也按同一结论拦截。
            status, feedback_blocked = ask(
                site, ROOT_ROUTE + '/feedback',
                {'request_id': 'pass-a', 'action_id': 'fb-confirm-a', 'kind': 'confirm_route'})
            self.assertEqual(status, 409)
            self.assertEqual(feedback_blocked['error'], 'pass_suspended')

            # HTTP 并发重试同一份更正只落一条台账。
            doc = correction_document('corr-http-concurrent', value=200.0)
            with ThreadPoolExecutor(max_workers=4) as pool:
                replies = list(pool.map(
                    lambda _: ask(site, '/api/admin/corrections', doc, token='terminal-operator'),
                    range(4)))
            self.assertTrue(all(status == 200 for status, _ in replies))
            with self.desk.ledger.transaction() as tx:
                count = tx.sql.execute(
                    "SELECT COUNT(*) FROM corrections WHERE correction_id='corr-http-concurrent'").fetchone()[0]
            self.assertEqual(count, 1)


class TestCorrectionCli(unittest.TestCase):
    def test_cli_load_corrections_readback_passes_and_confirm(self):
        with TemporaryDirectory() as directory:
            db = Path(directory) / 'cli.sqlite3'
            env = os.environ | {'PYTHONPATH': str(Path(__file__).resolve().parents[1] / 'src')}

            def run(*args):
                return subprocess.run([sys.executable, '-m', 'bookrelay', '--db', str(db), *args],
                                     capture_output=True, text=True, env=env, timeout=30)

            seeded = run('seed')
            self.assertEqual(seeded.returncode, 0, seeded.stderr)

            correction = {'correction_id': 'cli-corr-1', 'reason': 'CLI 更正', 'rows': [
                {'identifier': 'relay-north', 'field': 'travel_seconds', 'schema': 2,
                 'unit': 's', 'value': 900.0, 'origin': 'station'}]}
            corr_file = Path(directory) / 'corr.json'
            corr_file.write_text(json.dumps(correction, ensure_ascii=False), encoding='utf-8')
            first = run('load', 'corrections', str(corr_file))
            self.assertEqual(first.returncode, 0, first.stderr)
            self.assertFalse(json.loads(first.stdout)['duplicate'])
            second = run('load', 'corrections', str(corr_file))
            self.assertEqual(second.returncode, 0, second.stderr)
            self.assertTrue(json.loads(second.stdout)['duplicate'])

            query_file = Path(directory) / 'query.json'
            query_file.write_text(json.dumps(
                {'request_id': 'cli-look', 'subject': 'cli-reader', 'text': '童书接力',
                 'amount': 2, 'bag_count': 2.0, 'limit': 4}, ensure_ascii=False), encoding='utf-8')
            asked = run('relay', '--input', str(query_file))
            self.assertEqual(asked.returncode, 0, asked.stderr)

            readback = run('receipt', 'cli-look')
            self.assertEqual(readback.returncode, 0, readback.stderr)
            receipt = json.loads(readback.stdout)
            self.assertEqual(receipt['trip_review']['status'], 'proceed')
            self.assertIn('cli-corr-1', receipt['trip_review']['correction_ids'])

            listing = run('passes', '--actor', 'reader')
            self.assertEqual(listing.returncode, 0, listing.stderr)
            items = json.loads(listing.stdout)
            self.assertIn('cli-look', {item['request_id'] for item in items})

            confirm_file = Path(directory) / 'confirm.json'
            confirm_file.write_text(json.dumps(
                {'request_id': 'cli-look', 'action_id': 'cli-confirm-1'}, ensure_ascii=False), encoding='utf-8')
            confirmed = run('confirm', str(confirm_file))
            self.assertEqual(confirmed.returncode, 0, confirmed.stderr)
            self.assertTrue(json.loads(confirmed.stdout)['confirmed'])


if __name__ == '__main__':
    unittest.main()

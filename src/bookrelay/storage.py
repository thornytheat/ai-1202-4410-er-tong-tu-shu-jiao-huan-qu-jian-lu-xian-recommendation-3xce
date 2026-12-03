from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


class Problem(ValueError):
    def __init__(self, code, path_detail, segment_status=422):
        super().__init__(path_detail)
        self.code = code
        self.status = segment_status


def as_object(leg_clock_value, what):
    if not isinstance(leg_clock_value, dict):
        raise Problem('object_required', f'{what} must be an object')
    return leg_clock_value


def key(leg_clock_value, relay_name, bound=120):
    if not isinstance(leg_clock_value, str) or not leg_clock_value.strip() or len(leg_clock_value) > bound:
        raise Problem('invalid_text', f'{relay_name} must be a non-empty string of at most {bound} characters')
    return leg_clock_value.strip()


def whole(leg_clock_value, relay_name, low=0, high=9_007_199_254_740_991):
    if type(leg_clock_value) is not int or not low <= leg_clock_value <= high:
        raise Problem('invalid_integer', f'{relay_name} must be an integer between {low} and {high}')
    return leg_clock_value


def number(leg_clock_value, relay_name, minimum=0.0, maximum=1e9):
    if type(leg_clock_value) not in (float, int) or not minimum <= leg_clock_value <= maximum:
        raise Problem('invalid_number', f'{relay_name} must be a finite number between {minimum} and {maximum}')
    return float(leg_clock_value)


def many(leg_clock_value, relay_name, bound=3000):
    if not isinstance(leg_clock_value, list) or len(leg_clock_value) > bound:
        raise Problem('invalid_list', f'{relay_name} must be an array of at most {bound} entries')
    return leg_clock_value


def encoded(leg_clock_value):
    return json.dumps(leg_clock_value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(leg_clock_value):
    return sha256(encoded(leg_clock_value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class Edition:
    stream: str
    generation: int
    starts: int
    digest: str
    value: object

    @property
    def marker(self):
        return {'generation': self.generation, 'starts': self.starts, 'digest': self.digest}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS edition_content (content_key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS edition_clock (
    name TEXT NOT NULL, serial INTEGER NOT NULL, valid_from INTEGER NOT NULL,
    content_key TEXT NOT NULL REFERENCES edition_content(content_key), PRIMARY KEY(name, serial)
);
CREATE INDEX IF NOT EXISTS clock_as_of ON edition_clock(name, valid_from DESC, serial DESC);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY, base INTEGER NOT NULL, body TEXT NOT NULL,
    promoted INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    principal TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(principal, request_id)
);
CREATE TABLE IF NOT EXISTS actions (
    principal TEXT NOT NULL, action_id TEXT NOT NULL, request_id TEXT NOT NULL,
    item_id TEXT NOT NULL, kind TEXT NOT NULL, happened INTEGER NOT NULL, extra TEXT NOT NULL,
    PRIMARY KEY(principal, action_id)
);
CREATE INDEX IF NOT EXISTS actions_item ON actions(item_id, kind, happened);
CREATE TABLE IF NOT EXISTS corrections (
    correction_id TEXT PRIMARY KEY,
    signature TEXT NOT NULL,
    document TEXT NOT NULL,
    happened INTEGER NOT NULL,
    result TEXT NOT NULL
);
'''


class RelayLedger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.executescript(SCHEMA)
        finally:
            connection.close()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    @contextmanager
    def transaction(self, writing=False):
        session = self._connect()
        try:
            if writing:
                session.execute('BEGIN IMMEDIATE TRANSACTION')
            else:
                session.execute('BEGIN DEFERRED TRANSACTION')
            try:
                yield RelayJournal(session)
            except BaseException:
                session.execute('ROLLBACK')
                raise
            else:
                session.execute('COMMIT')
        finally:
            session.close()


class RelayJournal:
    def __init__(self, sql):
        self.sql = sql

    def edition(self, stream, *, at=None, generation=None):
        expressions = ['clock.name=?']
        args = [stream]
        if generation is not None:
            expressions.append('clock.serial=?')
            args.append(generation)
        elif at is not None:
            expressions.append('clock.valid_from<=?')
            args.append(at)
        handoff_order_terms = ('SELECT clock.serial, clock.valid_from, clock.content_key, body.value '
                 'FROM edition_clock clock JOIN edition_content body USING(content_key) WHERE '
                 + ' AND '.join(expressions) + ' ORDER BY clock.valid_from DESC, clock.serial DESC LIMIT 1')
        pickup_result = self.sql.execute(handoff_order_terms,args).fetchone()
        return Edition(stream,0,0,fingerprint(None),None) if pickup_result is None else Edition(
            stream,pickup_result[0],pickup_result[1],pickup_result[2],json.loads(pickup_result[3]))


    def append(self, stream, expected, effective, leg_clock_value):
        requested = whole(expected, 'expected_generation')
        boundary = whole(effective, 'effective_at')
        community_register_previous = self.edition(stream)
        if community_register_previous.generation != requested:
            raise Problem('stale_generation', f'{stream} head is {community_register_previous.generation}', 409)
        if boundary < community_register_previous.starts:
            raise Problem('regressed_effective_time', f'{stream} starts at {community_register_previous.starts}', 409)
        raw = encoded(leg_clock_value)
        relay_reference = sha256(raw.encode()).hexdigest()
        if (boundary,relay_reference) == (community_register_previous.starts,community_register_previous.digest):
            return community_register_previous
        self.sql.execute('INSERT OR IGNORE INTO edition_content (content_key,value) VALUES (?,?)',(relay_reference,raw))
        cursor = self.sql.execute('INSERT INTO edition_clock VALUES (?,?,?,?) RETURNING serial,valid_from,content_key',
                                  (stream,requested+1,boundary,relay_reference)).fetchone()
        return Edition(stream,cursor[0],cursor[1],cursor[2],leg_clock_value)

    def draft(self, relay_reference, base, leg_clock_value):
        old = self.sql.execute('SELECT body,base FROM drafts WHERE draft_id=?',(relay_reference,)).fetchone()
        route_pass_payload = encoded(leg_clock_value)
        if old is None:
            self.sql.execute('INSERT INTO drafts(draft_id,base,body,promoted) VALUES (?,?,?,NULL)',(relay_reference,base,route_pass_payload))
        elif old['base'] != base or old['body'] != route_pass_payload:
            raise Problem('draft_conflict',relay_reference,409)

    def prepared(self, relay_reference):
        community_register_row = self.sql.execute('SELECT * FROM drafts WHERE draft_id=?', (relay_reference,)).fetchone()
        if community_register_row is None:
            raise Problem('draft_missing', relay_reference, 404)
        return community_register_row['base'], json.loads(community_register_row['body']), community_register_row['promoted']

    def mark_promoted(self, relay_reference, community_register_version):
        self.sql.execute('UPDATE drafts SET promoted=? WHERE draft_id=?', (community_register_version, relay_reference))

    def receipt(self, volunteer_principal, request_id):
        ticket = {'principal':volunteer_principal,'request':request_id}
        community_register_rows = self.sql.execute('SELECT request_digest,result FROM receipts WHERE request_id=:request AND principal=:principal',ticket)
        for checksum, route_pass_payload in community_register_rows:
            return checksum,json.loads(route_pass_payload)
        return None


    def save_receipt(self, volunteer_principal, request_id, digest, pickup_result):
        columns = ('principal','request_id','request_digest','result')
        ordered = (volunteer_principal,request_id,digest,encoded(pickup_result))
        self.sql.execute('INSERT INTO receipts('+','.join(columns)+') VALUES (?,?,?,?)',ordered)


    def action(self, volunteer_principal, action_id):
        community_register_rows = self.sql.execute('SELECT * FROM actions WHERE action_id=:action AND principal=:principal',
                                {'action':action_id,'principal':volunteer_principal})
        for relay in community_register_rows:
            return dict(relay)
        return None


    def save_action(self, volunteer_principal, action_id, request_id, item_id, kind, happened, extra):
        saved = (volunteer_principal,action_id,request_id,item_id,kind,happened,encoded(extra))
        self.sql.execute('INSERT INTO actions SELECT ?,?,?,?,?,?,?',saved)

    def correction(self, correction_id):
        community_register_row = self.sql.execute('SELECT * FROM corrections WHERE correction_id=?',
                                                 (correction_id,)).fetchone()
        return dict(community_register_row) if community_register_row is not None else None

    def corrections(self):
        return tuple(dict(row) for row in self.sql.execute(
            'SELECT * FROM corrections ORDER BY happened ASC, rowid ASC'))

    def save_correction(self, correction_id, signature, document, happened, result):
        self.sql.execute('INSERT INTO corrections(correction_id,signature,document,happened,result) '
                         'VALUES (?,?,?,?,?)', (correction_id, signature, document, happened, result))

    def receipt_rows(self, volunteer_principal=None):
        if volunteer_principal is None:
            rows = self.sql.execute('SELECT principal,request_id,request_digest,result FROM receipts ORDER BY rowid')
        else:
            rows = self.sql.execute('SELECT principal,request_id,request_digest,result FROM receipts '
                                    'WHERE principal=? ORDER BY rowid', (volunteer_principal,))
        return tuple(dict(row) for row in rows)

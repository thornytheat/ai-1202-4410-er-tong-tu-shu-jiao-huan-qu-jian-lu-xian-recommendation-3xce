from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from urllib.parse import parse_qs, urlsplit

from .storage import Problem, encoded


ROOT_ROUTE = '/api/relay'
MAX_BODY = 1_000_000
LOG = logging.getLogger(__name__)


class Service(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, desk, operator=None, readers=None):
        self.desk = desk
        self.operator = operator
        self.readers = readers or {}
        super().__init__(address, JSONHandler)

    def principal(self, authorization, operator=False):
        if authorization is None and not operator:
            return 'reader'
        protocol, _, secret = (authorization or '').partition(' ')
        if protocol.lower() != 'bearer' or not secret.isascii():
            raise Problem('unauthenticated','authorization requires an ASCII bearer key',401)
        principal_ids = self.readers if not operator else {'operator':self.operator}
        verified = tuple(identifier for identifier, key_value in principal_ids.items()
                         if key_value is not None and compare_digest(secret,key_value))
        if verified:
            return verified[0]
        if operator:
            raise Problem('operator_required','edition writes need operator access',403)
        raise Problem('unauthenticated','no matching reader identity',401)

    def routes(self):
        base = ['GET /healthz', 'GET /routes', f'POST {ROOT_ROUTE}', f'GET {ROOT_ROUTE}/receipt?request_id=…',
                f'POST {ROOT_ROUTE}/feedback', f'POST {ROOT_ROUTE}/confirm', f'GET {ROOT_ROUTE}/passes',
                'GET /api/admin/editions']
        return base + [f'POST /api/admin/{name}' for name in self.desk.commands]


class JSONHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def log_message(self, format, *args):
        if len(args) >= 2:
            LOG.info('HTTP %s %s', self.command, args[1])

    def send_json(self, status, response):
        blob = encoded(response).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(blob)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(blob)

    def payload(self):
        scheme = self.headers.get('Content-Type')
        if not scheme or self.headers.get_content_type() not in {'application/json'}:
            raise Problem('invalid_content_type','body format must be application/json',415)
        bound = self.headers.get('Content-Length','').encode('ascii','ignore')
        if len(bound)>12 or not bound.isdigit() or len(bound)!=len(self.headers.get('Content-Length','')):
            raise Problem('length_required','a bounded byte count is required',411)
        wanted = int(bound)
        if wanted < 1 or MAX_BODY < wanted:
            raise Problem('oversize_body','unacceptable body size',413)
        raw = self.rfile.read(wanted)
        if len(raw) != wanted:
            raise Problem('invalid_json','incomplete document',400)
        try:
            text = raw.decode(encoding='utf-8')
            return json.loads(text,parse_constant=reject_number)
        except (ValueError,RecursionError) as exc:
            raise Problem('invalid_json','could not parse JSON body',400) from exc

    def dispatch(self):
        endpoint = urlsplit(self.path)
        server = self.server
        desk = server.desk
        path = endpoint.path
        if self.command == 'GET':
            if path == '/healthz':
                return {'service':'bookrelay','engine':'sqlite-wal','status':'ok'}
            if path == '/routes':
                return {'routes':server.routes()}
        if path.startswith('/api/admin/'):
            server.principal(self.headers.get('Authorization'),operator=True)
            action = path[len('/api/admin/'):]
            if action == 'editions' and self.command == 'GET':
                return desk.editions()
            if action in desk.commands and self.command == 'POST':
                return desk.manage(action,self.payload())
        if path.removeprefix(ROOT_ROUTE) != path:
            resource = path[len(ROOT_ROUTE):]
            if resource not in ('', '/receipt', '/receipt/confirm', '/feedback', '/confirm',
                                '/route-confirm', '/passes', '/pass', '/receipts'):
                raise Problem('route_missing','unknown resource',404)
            reader = server.principal(self.headers.get('Authorization'))
            if (resource,self.command) == ('','POST'):
                return desk.search(self.payload(),reader)
            if (resource,self.command) == ('/feedback','POST'):
                return desk.feedback(reader,self.payload())
            if resource in ('/confirm', '/route-confirm', '/receipt/confirm') and self.command == 'POST':
                return desk.confirm_route(reader,self.payload())
            if resource in ('/passes', '/pass', '/receipts') and self.command == 'GET':
                return desk.passes(reader)
            if (resource,self.command) == ('/receipt','GET'):
                keys = parse_qs(endpoint.query,max_num_fields=8,keep_blank_values=True).get('request_id',())
                if len(keys) == 1:
                    return desk.receipt(reader,keys[0])
                raise Problem('invalid_request_id','receipt requires a request identifier',400)
        raise Problem('route_missing','consult the routes index',404)

    def respond(self):
        try:
            body = self.dispatch()
            self.send_json(200, body)
        except Problem as error:
            self.send_json(error.status, {'error': error.code, 'detail': str(error)})
        except (ValueError, TimeoutError):
            self.send_json(400, {'error': 'bad_request'})
        except (BrokenPipeError, ConnectionResetError):
            return

    do_GET = respond
    do_POST = respond


def reject_number(value):
    raise ValueError(f'{value} is not a JSON number')


def credentials():
    operator = os.getenv('SEARCH_OPERATOR_KEY') or None
    tokens = json.loads(os.getenv('SEARCH_READER_KEYS') or '{}')
    if not isinstance(tokens, dict) or any(not isinstance(key, str) or not key.isascii() or not key
                                           for key in tokens.values()):
        raise ValueError('SEARCH_READER_KEYS must map principal names to ASCII keys')
    if operator and not operator.isascii():
        raise ValueError('SEARCH_OPERATOR_KEY must be ASCII')
    if len(set(tokens.values())) != len(tokens) or (operator is not None and operator in tokens.values()):
        raise ValueError('reader and operator keys must be distinct')
    if 'reader' in tokens:
        raise ValueError('reader is reserved for anonymous public access')
    return operator, tokens

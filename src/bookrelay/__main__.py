import argparse
import json
import logging
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from .desk import RelayDesk
from .fixtures import load_scenario, load_settings, stage_initial, walkthrough
from .server import Service, credentials
from .storage import Problem


def parser():
    root = argparse.ArgumentParser(prog='bookrelay', description='儿童图书交换取件路线推荐')
    root.add_argument('--db', default=os.environ.get('SEARCH_DB', 'state/desk.sqlite3'))
    root.add_argument('--settings', type=Path)
    commands = root.add_subparsers(dest='command', required=True)
    demo = commands.add_parser('demo', help='run the local business walkthrough')
    demo.add_argument('--dirty', action='store_true', help='apply a second edition with late and invalid rows')
    serve = commands.add_parser('serve', help='run the HTTP JSON service')
    serve.add_argument('--host', default='127.0.0.1')
    serve.add_argument('--port', type=int, default=8000)
    serve.add_argument('--seed', action='store_true')
    commands.add_parser('seed', help='load the local business register into an empty database')
    commands.add_parser('versions', help='show scheduled and active editions')
    inquiry = commands.add_parser('relay', help='evaluate a relay request')
    inquiry.add_argument('text', nargs='?')
    inquiry.add_argument('--input', type=Path, help='request JSON file containing filters and an optional as-of epoch')
    inquiry.add_argument('--request-id')
    inquiry.add_argument('--actor', default='reader')
    receipt = commands.add_parser('receipt', help='read a decision while its original editions remain valid')
    receipt.add_argument('request_id')
    receipt.add_argument('--actor', default='reader')
    passes = commands.add_parser('passes', help='list issued pickup passes with correction verdicts')
    passes.add_argument('--actor', default='reader')
    confirm = commands.add_parser('confirm', help='confirm a route; suspended passes are rejected')
    confirm.add_argument('input', type=Path)
    confirm.add_argument('--actor', default='reader')
    feedback = commands.add_parser('feedback', help='record an action about a presented result')
    feedback.add_argument('input', type=Path)
    feedback.add_argument('--actor', default='reader')
    upload = commands.add_parser('load', help='apply a versioned operational document')
    upload.add_argument('operation', choices=('stage', 'publish', 'restore', 'lexicon', 'restrictions',
                                              'observations', 'corrections'))
    upload.add_argument('input', type=Path)
    return root


def document(file):
    with file.open(encoding='utf-8') as handle:
        return json.load(handle)


def listen(engine, options):
    if options.seed:
        stage_initial(engine, load_scenario())
    logging.basicConfig(level=logging.INFO)
    machine, readers = credentials()
    with Service((options.host,options.port),engine,machine,readers) as endpoint:
        host, port = endpoint.server_address
        print(json.dumps(dict(service='bookrelay',host=host,port=port,status='listening')),flush=True)
        try:
            endpoint.serve_forever()
        except KeyboardInterrupt:
            return


def command(args):
    config = load_settings(args.settings)
    if args.command == 'demo':
        with TemporaryDirectory(prefix='bookrelay-') as parent:
            seed = RelayDesk(Path(parent)/'rehearsal.sqlite3',config)
            return walkthrough(seed,dirty=args.dirty)
    engine = RelayDesk(args.db,config)
    operations = {
        'seed':lambda: {'seeded':stage_initial(engine,load_scenario()),'editions':engine.editions()},
        'versions':engine.editions,
        'receipt':lambda: engine.receipt(args.actor,args.request_id),
        'passes':lambda: engine.passes(args.actor),
        'confirm':lambda: engine.confirm_route(args.actor,document(args.input)),
        'feedback':lambda:engine.feedback(args.actor,document(args.input)),
        'load':lambda:engine.manage(args.operation,document(args.input)),
    }
    if args.command in operations:
        return operations[args.command]()
    if args.command == 'serve':
        return listen(engine,args)
    record = document(args.input) if args.input else dict(text=args.text,request_id=args.request_id)
    return engine.search(record,args.actor)


def main():
    args = parser().parse_args()
    try:
        out = command(args)
        if out is not None:
            print(json.dumps(out, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (ValueError, OSError, sqlite3.Error) as error:
        print(json.dumps({'error': error.code if isinstance(error, Problem) else 'operation_failed',
                          'detail': str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == '__main__':
    raise SystemExit(main())

"""Tests only: a stand-in for Antigravity's language server on 127.0.0.1. Started under a copy of
python.exe named like the real server (language_server_windows_x64.exe or agy.exe) with the real
flags, it answers GetUserStatus and RetrieveUserQuotaSummary with the unit tests' fixtures, only
when the X-Codeium-Csrf-Token header carries the expected token. Every request is logged."""
import http.server
import json
import os
import sys

repo = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
TOKEN, PORT, LOG = os.environ['STAND_IN_TOKEN'], int(os.environ['STAND_IN_PORT']), os.environ['STAND_IN_LOG']


def fixtures():
    source = open(os.path.join(repo, 'tests', 'test_quota_codeium.py'), encoding='utf-8').read()
    start = source.index('NOW = time.time()')
    end = source.index('\n\n\n', source.index('SUMMARY = {'))
    from datetime import datetime, timezone
    space = {'time': __import__('time'), 'os': os, 'datetime': datetime, 'timezone': timezone}
    exec(compile('\n'.join(line for line in source[start:end].splitlines()
                           if not line.startswith(('UID =', 'SERVER ='))), 'fixtures', 'exec'), space)
    return space['STATUS'], space['SUMMARY']


STATUS, SUMMARY = fixtures()


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        method = self.path.rsplit('/', 1)[-1]
        ok = self.headers.get('X-Codeium-Csrf-Token') == TOKEN
        with open(LOG, 'a', encoding='utf-8') as log:
            log.write(f'{method} token={"ok" if ok else "WRONG"}\n')
        body = {'GetUserStatus': STATUS, 'RetrieveUserQuotaSummary': SUMMARY}.get(method)
        if not ok or body is None:
            self.send_response(403 if not ok else 404); self.end_headers(); return
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Content-Length', str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


http.server.HTTPServer(('127.0.0.1', PORT), Handler).serve_forever()

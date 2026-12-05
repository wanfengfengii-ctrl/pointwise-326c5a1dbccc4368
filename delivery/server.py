import argparse
from contextlib import closing, contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import sqlite3
from urllib.parse import parse_qs, urlsplit

from arrangement.revisions import RevisionNotFound, RevisionStore
from arrangement.workbench import (render_draft_page, render_revision_page, submit_accompaniment_form,
                                   submit_draft_form)
from delivery.archive import IssueArchive, IssueNotFound
from delivery.patch import issue_patch_response
from delivery.workbench import (issued_audio_response, render_issue_page, render_issued_mix_page,
                                submit_issue_form)
from recordings.catalog import SourceTakeNotFound, TakeCatalog
from recordings.workbench import (render_recordings_page, render_source_page, source_audio_response,
                                  submit_recording_form)
from rendering.proofs import ProofNotFound, ProofStore
from rendering.workbench import proof_audio_response, render_proof_page, submit_proof_form
from review.decisions import DecisionStore
from review.workbench import render_review_page, render_review_queue, submit_review_form
from workbench_db import atomic_write, connect_database
from workbench_web import InvalidForm, Response, error_page, page


MAX_REQUEST_BYTES = 8 * 1024 * 1024
NUMBERED_PATH = re.compile(r'/(sources|revisions|proofs|reviews|issues)/([1-9][0-9]{0,18})(/audio)?')


@dataclass(frozen=True)
class Workbench:
    connection: sqlite3.Connection
    takes: TakeCatalog
    revisions: RevisionStore
    proofs: ProofStore
    decisions: DecisionStore
    archive: IssueArchive


@contextmanager
def open_workbench(database, *, initialize=True):
    with closing(connect_database(database)) as connection:
        desk = Workbench(connection, TakeCatalog(connection), RevisionStore(connection),
                         ProofStore(connection), DecisionStore(connection), IssueArchive(connection))
        if initialize:
            with atomic_write(connection):
                for store in (desk.takes, desk.revisions, desk.proofs, desk.decisions, desk.archive):
                    store.ensure_schema()
        yield desk


def _numbered_path(path):
    match = NUMBERED_PATH.fullmatch(path)
    if match is None:
        return None
    section, digits, audio_suffix = match.groups()
    number = int(digits)
    if number > 2**63 - 1:
        return None
    return section, number, bool(audio_suffix)


def _read(desk, path, query):
    if path == '/':
        return page('配音工作台', '''<ul>
<li><a href="/recordings">登记录段、回听与打开工作稿</a></li>
<li><a href="/reviews">听固定整稿并办理校样</a></li>
<li><a href="/issue">签发或领取交片</a></li></ul>''')
    if path == '/recordings':
        return render_recordings_page(desk.takes, query.get('program', [''])[0].strip())
    if path == '/draft':
        return render_draft_page(desk.revisions, desk.takes, query.get('program', [''])[0].strip())
    if path == '/reviews':
        return render_review_queue(desk.proofs, desk.decisions)
    if path == '/issue':
        return render_issue_page(desk.archive, query.get('proof', [''])[0], query.get('approval', [''])[0])
    if path == '/issue/patch':
        return issue_patch_response(desk.archive, query)

    location = _numbered_path(path)
    if location is None:
        return error_page(404, '没有这个页面')
    section, number, audio = location
    if section == 'sources':
        handler = source_audio_response if audio else render_source_page
        return handler(desk.takes, number)
    if section == 'proofs':
        handler = proof_audio_response if audio else render_proof_page
        return handler(desk.proofs, number)
    if section == 'issues':
        handler = issued_audio_response if audio else render_issued_mix_page
        return handler(desk.archive, number)
    if section == 'revisions' and not audio:
        return render_revision_page(desk.revisions, desk.takes, number)
    if section == 'reviews' and not audio:
        return render_review_page(desk.proofs, desk.decisions, number)
    return error_page(404, '没有这个页面')


def _form(content_type, body):
    if content_type.split(';', 1)[0].strip().lower() != 'application/x-www-form-urlencoded':
        raise InvalidForm('需要网页表单')
    values = parse_qs(body.decode('utf-8'), keep_blank_values=True, errors='strict', max_num_fields=64)
    if any(len(entries) != 1 for entries in values.values()):
        raise InvalidForm('表单字段不能重复')
    return {name: entries[0] for name, entries in values.items()}


def _write(desk, path, content_type, body):
    if path == '/recordings':
        return submit_recording_form(desk.takes, content_type, body)
    location = _numbered_path(path)
    review_path = location is not None and location[0] == 'reviews' and not location[2]
    if path not in ('/draft', '/accompaniment', '/proofs', '/issue') and not review_path:
        return error_page(404, '没有这个办理入口')
    try:
        fields = _form(content_type, body)
    except ValueError as exc:
        return error_page(422, str(exc))
    if path == '/draft':
        return submit_draft_form(desk.revisions, desk.takes, fields)
    if path == '/accompaniment':
        return submit_accompaniment_form(desk.revisions, desk.takes, fields)
    if path == '/proofs':
        return submit_proof_form(desk.proofs, desk.revisions, desk.takes, fields)
    if path == '/issue':
        return submit_issue_form(desk.archive, desk.proofs, desk.decisions, fields)
    return submit_review_form(desk.proofs, desk.decisions, location[1], fields)


def _audio_range(response, requested_range):
    size = len(response.body)
    match = re.fullmatch(r'bytes=([0-9]{0,19})-([0-9]{0,19})', requested_range)
    if match:
        first, last = match.groups()
        if first:
            start = int(first)
            end = min(size - 1, int(last)) if last else size - 1
        else:
            start, end = max(0, size - int(last or '0')), size - 1
        if start <= end:
            headers = response.headers + (('Content-Range', f'bytes {start}-{end}/{size}'),)
            return Response(206, response.body[start:end + 1], response.content_type, headers)
    return Response(416, b'', response.content_type,
                    response.headers + (('Content-Range', f'bytes */{size}'),))


class _Handler(BaseHTTPRequestHandler):
    def _send(self, response):
        self.send_response(response.status)
        self.send_header('Content-Type', response.content_type)
        self.send_header('Content-Length', str(len(response.body)))
        self.send_header('X-Content-Type-Options', 'nosniff')
        for name, value in response.headers:
            self.send_header(name, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(response.body)

    def _dispatch(self, *, writing=False):
        try:
            target = urlsplit(self.path)
        except ValueError:
            self._send(error_page(400, '请求地址无效'))
            return
        try:
            with open_workbench(self.server.database, initialize=False) as desk:
                if writing:
                    response = self._post(desk, target.path)
                else:
                    query = parse_qs(target.query, keep_blank_values=True)
                    response = _read(desk, target.path, query)
        except (SourceTakeNotFound, RevisionNotFound, ProofNotFound, IssueNotFound) as exc:
            response = error_page(404, str(exc))
        requested_range = self.headers.get('Range')
        if not writing and response.content_type == 'audio/wav' and requested_range:
            response = _audio_range(response, requested_range)
        self._send(response)

    def _post(self, desk, path):
        length = self.headers.get('Content-Length', '')
        if not re.fullmatch(r'[0-9]{1,10}', length):
            return error_page(400, '请求长度无效')
        size = int(length)
        if size > MAX_REQUEST_BYTES:
            return error_page(413, '上传表单超过 8 MiB')
        body = self.rfile.read(size)
        if len(body) != size:
            return error_page(400, '请求内容不完整')
        return _write(desk, path, self.headers.get('Content-Type', ''), body)

    def do_GET(self):
        self._dispatch()

    def do_HEAD(self):
        self._dispatch()

    def do_POST(self):
        self._dispatch(writing=True)

    def log_request(self, code='-', size='-'):
        if str(code).startswith('5'):
            super().log_request(code, size)


def create_server(database, port=0):
    with open_workbench(database):
        pass
    server = ThreadingHTTPServer(('127.0.0.1', port), _Handler)
    server.database = database
    return server


def main(argv=None):
    parser = argparse.ArgumentParser(description='槐声社区配音工坊的本地工作台')
    parser.add_argument('--db', default='workbench.sqlite3')
    parser.add_argument('--port', type=int, default=8765)
    options = parser.parse_args(argv)
    with create_server(options.db, options.port) as server:
        print(f'http://127.0.0.1:{server.server_port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return 0
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

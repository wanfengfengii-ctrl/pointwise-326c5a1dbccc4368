import argparse
from contextlib import closing
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import urlsplit

from arrangement.drafts import DraftCommand, save_draft
from arrangement.tracks import TrackLayout, TrackPlacement
from delivery.issue import issue_mix
from delivery.server import _Handler, _audio_range, open_workbench
from recordings.intake import register_take
from recordings.pcm import decode_pcm_wav, encode_pcm_wav
from rendering.proofs import freeze_proof
from review.decisions import record_decision
from seed_demo import seed_workbench
from workbench_db import atomic_write, connect_database
from workbench_web import Response, audio_player, error_page, text, wav_response


def install(connection, program, issue_id, wav, capacity):
    if not program.strip() or issue_id < 1 or capacity < 0:
        raise ValueError('须提供节目、正整数交片号及非负补片位容量')
    pcm = bytes(value + 128 for value in decode_pcm_wav(wav))
    with atomic_write(connection):
        connection.execute('''CREATE TABLE IF NOT EXISTS audio_bay (
            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
            program TEXT NOT NULL,
            issue_id INTEGER NOT NULL CHECK(issue_id > 0),
            sample_count INTEGER NOT NULL CHECK(sample_count > 0),
            capacity INTEGER NOT NULL CHECK(capacity >= 0),
            full_pcm BLOB NOT NULL CHECK(typeof(full_pcm) = 'blob' AND length(full_pcm) = sample_count),
            spare_pcm BLOB NOT NULL DEFAULT X'' CHECK(typeof(spare_pcm) = 'blob' AND length(spare_pcm) <= capacity)
        )''')
        if connection.execute('SELECT 1 FROM audio_bay').fetchone() is not None:
            raise ValueError('本机已有整片')
        connection.execute('''INSERT INTO audio_bay
            (singleton, program, issue_id, sample_count, capacity, full_pcm)
            VALUES (1, ?, ?, ?, ?, ?)''', (program.strip(), issue_id, len(pcm), capacity, pcm))


def read_bay(connection):
    row = connection.execute('SELECT * FROM audio_bay WHERE singleton = 1').fetchone()
    if row is None:
        raise ValueError('接班机尚未领入整片')
    return row


def measure(connection):
    row = read_bay(connection)
    return {'full_samples': len(row['full_pcm']), 'spare_samples': len(row['spare_pcm']),
            'sample_count': row['sample_count'], 'capacity': row['capacity']}


def read_page(connection, path):
    if path == '/health':
        return Response(200, b'ok\n', 'text/plain; charset=utf-8')
    if path not in ('/', '/audio'):
        return error_page(404, '没有这个接班页')
    row = read_bay(connection)
    if path == '/audio':
        return wav_response(encode_pcm_wav(value - 128 for value in row['full_pcm']))
    player = audio_player('/audio', '已领整片')
    body = ('<!doctype html><html lang="zh-CN"><meta charset="utf-8">'
            '<title>配音接班机</title><main><h1>配音接班机</h1>'
            f'<p>节目 {text(row["program"])} · 在用交片 #{row["issue_id"]}</p>'
            f'<p>整片 {row["sample_count"]} 样值 · 补片位 {row["capacity"]} 样值</p>'
            f'{player}</main></html>')
    return Response(200, body.encode('utf-8'))


class StationHandler(_Handler):
    def _dispatch(self, *, writing=False):
        if writing:
            self._send(error_page(405, '当前入口仅供查阅'))
            return
        with closing(connect_database(self.server.database)) as connection:
            response = read_page(connection, urlsplit(self.path).path)
        requested_range = self.headers.get('Range')
        if response.content_type == 'audio/wav' and requested_range:
            response = _audio_range(response, requested_range)
        self._send(response)


def create_station(database, port=0):
    if not Path(database).is_file():
        raise ValueError('先领入整片')
    with closing(connect_database(database)) as connection:
        read_bay(connection)
    server = ThreadingHTTPServer(('127.0.0.1', port), StationHandler)
    server.database = database
    return server


def fixture_issues(desk):
    if desk.takes.list_programs():
        raise ValueError('样例须用新的馆台库')
    first = desk.archive.get(seed_workbench(desk, 'short'))
    results = [first]
    seen = first.manifest.revision_id
    for label, samples in (('乙', [100, 90]), ('丙', [100, 50]),
                           ('丁', [99, 50]), ('戊', [100, 70])):
        take = register_take(desk.takes, 'P', label, encode_pcm_wav(samples))
        layout = TrackLayout(TrackPlacement(take.take_id, 0), None, False)
        revision = save_draft(desk.revisions, desk.takes, DraftCommand('P', seen, layout))
        proof = freeze_proof(desk.proofs, desk.revisions, desk.takes, revision.id)
        approval = record_decision(desk.decisions, desk.proofs, proof.id, 'approve', '样例校样')
        results.append(issue_mix(desk.archive, desk.proofs, desk.decisions, proof.id, approval.id))
        seen = revision.id
    return results


def make_sample(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    source_db, station_db = directory / 'source.sqlite3', directory / 'station.sqlite3'
    if source_db.exists() or station_db.exists():
        raise ValueError('样例目录已有馆台或接班库')
    with open_workbench(source_db) as desk:
        issues = fixture_issues(desk)
    first = issues[0]
    with closing(connect_database(station_db)) as connection:
        install(connection, first.manifest.program, first.id, first.wav, 1)
    return station_db, issues


def check_initial_station():
    with TemporaryDirectory() as directory:
        database, issues = make_sample(directory)
        expected = [(100, 70), (100, 90), (100, 50), (99, 50), (100, 70)]
        if [decode_pcm_wav(issue.wav) for issue in issues] != expected:
            raise RuntimeError('馆台样例交片声音不符')
        with closing(connect_database(database)) as connection:
            if measure(connection) != {'full_samples': 2, 'spare_samples': 0,
                                       'sample_count': 2, 'capacity': 1}:
                raise RuntimeError('初装容量不符')
            try:
                connection.execute('UPDATE audio_bay SET spare_pcm = ?', (b'01',))
            except sqlite3.IntegrityError:
                pass
            else:
                raise RuntimeError('槽位没有拒绝超容量写入')
        for _ in range(2):
            with create_station(database) as server:
                thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
                thread.start()
                try:
                    with closing(HTTPConnection('127.0.0.1', server.server_port, timeout=5)) as client:
                        client.request('GET', '/audio')
                        response = client.getresponse()
                        if response.status != 200 or response.read() != issues[0].wav:
                            raise RuntimeError('接班机整片声音不符')
                        client.request('GET', '/audio', headers={'Range': 'bytes=45-45'})
                        response = client.getresponse()
                        if response.status != 206 or response.getheader('Content-Range') != 'bytes 45-45/46' or response.read() != b'\xc6':
                            raise RuntimeError('接班机末样值不符')
                finally:
                    server.shutdown()
                    thread.join()
    print('初装交片 #1 已重开读回，末样值 70。')


def main():
    parser = argparse.ArgumentParser(description='独立的配音接班机')
    commands = parser.add_subparsers(dest='command', required=True)
    init = commands.add_parser('init')
    init.add_argument('--db', required=True)
    init.add_argument('--program', required=True)
    init.add_argument('--issue', type=int, required=True)
    init.add_argument('--wav', type=Path, required=True)
    init.add_argument('--capacity', type=int, required=True)
    serve = commands.add_parser('serve')
    serve.add_argument('--db', required=True)
    serve.add_argument('--port', type=int, default=8766)
    commands.add_parser('inspect').add_argument('--db', required=True)
    commands.add_parser('sample').add_argument('--directory', required=True, type=Path)
    commands.add_parser('check')
    args = parser.parse_args()
    try:
        if args.command == 'init':
            wav = args.wav.read_bytes()
            with closing(connect_database(args.db)) as connection:
                install(connection, args.program, args.issue, wav, args.capacity)
        elif args.command == 'serve':
            with create_station(args.db, args.port) as server:
                print(f'http://127.0.0.1:{server.server_port}/', flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
        elif args.command == 'inspect':
            with closing(connect_database(args.db)) as connection:
                print(json.dumps(measure(connection), sort_keys=True))
        elif args.command == 'sample':
            station, issues = make_sample(args.directory)
            print(json.dumps({'issues': [issue.id for issue in issues], 'station': str(station)},
                             ensure_ascii=False))
        else:
            check_initial_station()
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f'{exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

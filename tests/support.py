from contextlib import ExitStack, closing, contextmanager
from dataclasses import dataclass
from http.client import HTTPConnection
from io import BytesIO
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.parse import urlencode
import wave

from delivery.server import create_server


def make_wav(samples, *, sample_rate=16_000, width=1, channels=1):
    output = BytesIO()
    if width == 1:
        frames = bytes(sample + 128 for sample in samples)
    else:
        frames = b''.join(sample.to_bytes(width, 'little', signed=True) for sample in samples)
    with wave.open(output, 'wb') as stream:
        stream.setparams((channels, width, sample_rate, 0, 'NONE', 'not compressed'))
        stream.writeframes(frames)
    return output.getvalue()


def wav_samples(raw):
    with wave.open(BytesIO(raw), 'rb') as stream:
        actual_format = (stream.getnchannels(), stream.getsampwidth(), stream.getframerate(), stream.getcomptype())
        if actual_format != (1, 1, 16_000, 'NONE'):
            raise AssertionError(f'Unexpected WAV format {actual_format}')
        pcm = stream.readframes(stream.getnframes())
        if len(pcm) != stream.getnframes():
            raise AssertionError('Incomplete WAV frames')
        return [value - 128 for value in pcm]


@dataclass(frozen=True)
class Reply:
    status: int
    headers: dict
    body: bytes

    @property
    def text(self):
        return self.body.decode('utf-8')

    def location(self):
        if self.status != 303:
            raise AssertionError(f'Expected redirect, got {self.status}: {self.body[:1500]!r}')
        return self.headers['location']


class Browser:
    def __init__(self, port):
        self.port = port

    def request(self, method, path, body=None, headers=None):
        with closing(HTTPConnection('127.0.0.1', self.port, timeout=5)) as connection:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            return Reply(response.status, {key.lower(): value for key, value in response.getheaders()},
                         response.read())

    def get(self, path):
        return self.request('GET', path)

    def post(self, path, **fields):
        return self.request('POST', path, urlencode(fields).encode('ascii'),
                            {'Content-Type': 'application/x-www-form-urlencoded'})

    def upload(self, program, source, wav):
        boundary = 'local-workbench-test-upload'
        parts = []
        for field, content in (('program', program), ('source', source)):
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"\r\n\r\n'
                         .encode('ascii') + content.encode('utf-8') + b'\r\n')
        parts.append((f'--{boundary}\r\nContent-Disposition: form-data; name="wav"; filename="take.wav"\r\n'
                      'Content-Type: audio/wav\r\n\r\n').encode('ascii') + wav + b'\r\n')
        parts.append(f'--{boundary}--\r\n'.encode('ascii'))
        return self.request('POST', '/recordings', b''.join(parts),
                            {'Content-Type': f'multipart/form-data; boundary={boundary}'})


@contextmanager
def running_browser(database):
    with create_server(database) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
        thread.start()
        try:
            yield Browser(server.server_port)
        finally:
            server.shutdown()
            thread.join()


def location_id(reply):
    return int(reply.location().rsplit('/', 1)[-1])


class WorkbenchTest(unittest.TestCase):
    def setUp(self):
        temp_dir = self.enterContext(TemporaryDirectory())
        self.database = Path(temp_dir) / 'bench.sqlite3'
        self.session = self.enterContext(ExitStack())
        self.restart()

    def restart(self):
        self.session.close()
        self.browser = self.session.enter_context(running_browser(self.database))

    def take(self, samples, source='原录', program='P'):
        return location_id(self.browser.upload(program, source, make_wav(samples)))

    def draft_submission(self, voice, *, bed=None, seen=None, voice_start=0, bed_start=0,
                         enabled=1, program='P'):
        return self.browser.post('/draft', program=program, seen='' if seen is None else seen,
                                 voice_id=voice, voice_start=voice_start,
                                 accompaniment_id='' if bed is None else bed,
                                 accompaniment_start=bed_start, enabled=enabled)

    def draft(self, voice, **options):
        return location_id(self.draft_submission(voice, **options))

    def proof(self, revision):
        return location_id(self.browser.post('/proofs', revision=revision))

    def decision(self, proof, kind='approve', note='听审通过'):
        result = self.browser.post(f'/reviews/{proof}', kind=kind, note=note)
        view = self.browser.get(result.location())
        self.assertEqual(view.status, 200)
        decision = re.search(r'data-decision-id="([0-9]+)"', view.text)
        self.assertIsNotNone(decision)
        return int(decision.group(1))

    def mix_wav(self, proof):
        audio = self.browser.get(f'/proofs/{proof}/audio')
        self.assertEqual(audio.status, 200)
        self.assertEqual(audio.headers['content-type'], 'audio/wav')
        return audio.body

    def issued_ids(self):
        page = self.browser.get('/issue')
        self.assertEqual(page.status, 200)
        return [int(number) for number in re.findall(r'href="/issues/([0-9]+)"', page.text)]

from dataclasses import dataclass
import sqlite3

from recordings.pcm import PCM_BIAS, SAMPLE_RATE, SAMPLE_WIDTH


@dataclass(frozen=True)
class SourceTake:
    id: int
    program: str
    source: str
    samples: tuple[int, ...]
    sample_rate: int = SAMPLE_RATE
    sample_width: int = SAMPLE_WIDTH

    @property
    def length(self):
        return len(self.samples)


@dataclass(frozen=True)
class TakeListing:
    id: int
    source: str
    length: int


class SourceTakeNotFound(LookupError):
    pass


class TakeCatalog:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def ensure_schema(self):
        self.connection.execute('''CREATE TABLE IF NOT EXISTS source_takes (
            id INTEGER PRIMARY KEY,
            program TEXT NOT NULL,
            source TEXT NOT NULL,
            pcm BLOB NOT NULL CHECK(length(pcm) > 0),
            sample_rate INTEGER NOT NULL CHECK(sample_rate = 16000),
            sample_width INTEGER NOT NULL CHECK(sample_width = 1)
        )''')
        self.connection.execute('''CREATE INDEX IF NOT EXISTS source_program
            ON source_takes(program, id)''')

    def add(self, program: str, source: str, samples: tuple[int, ...]) -> SourceTake:
        frames = bytes(value + PCM_BIAS for value in samples)
        cursor = self.connection.execute('''INSERT INTO source_takes
            (program, source, pcm, sample_rate, sample_width) VALUES (?, ?, ?, ?, ?)''',
            (program, source, frames, SAMPLE_RATE, SAMPLE_WIDTH))
        return SourceTake(cursor.lastrowid, program, source, samples)

    def get(self, take_id: int) -> SourceTake:
        row = self.connection.execute('SELECT * FROM source_takes WHERE id = ?', (take_id,)).fetchone()
        if row is None:
            raise SourceTakeNotFound(f'没有录段 #{take_id}')
        samples = tuple(value - PCM_BIAS for value in row['pcm'])
        return SourceTake(row['id'], row['program'], row['source'], samples,
                          row['sample_rate'], row['sample_width'])

    def list_for_program(self, program: str) -> list[TakeListing]:
        rows = self.connection.execute('''SELECT id, source, length(pcm) AS frames
            FROM source_takes WHERE program = ? ORDER BY id''', (program,))
        return [TakeListing(row['id'], row['source'], row['frames']) for row in rows]

    def list_programs(self) -> list[str]:
        rows = self.connection.execute('SELECT DISTINCT program FROM source_takes ORDER BY program')
        return [row['program'] for row in rows]

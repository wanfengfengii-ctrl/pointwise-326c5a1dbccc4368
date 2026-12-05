from dataclasses import dataclass
import sqlite3

from arrangement.tracks import TrackLayout, TrackPlacement
from workbench_db import atomic_write


@dataclass(frozen=True)
class DraftRevision:
    id: int
    program: str
    layout: TrackLayout


class DraftConflict(Exception):
    def __init__(self, current: DraftRevision | None):
        self.current = current
        current_number = '尚无现稿' if current is None else f'现稿修订 #{current.id}'
        super().__init__(f'所见修订已过期，{current_number}')


class RevisionNotFound(LookupError):
    pass


class RevisionStore:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def ensure_schema(self):
        self.connection.execute('''CREATE TABLE IF NOT EXISTS draft_revisions (
            id INTEGER PRIMARY KEY,
            program TEXT NOT NULL,
            voice_id INTEGER NOT NULL REFERENCES source_takes(id),
            voice_start INTEGER NOT NULL CHECK(voice_start >= 0),
            accompaniment_id INTEGER REFERENCES source_takes(id),
            accompaniment_start INTEGER CHECK(accompaniment_start >= 0),
            enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
            CHECK ((accompaniment_id IS NULL) = (accompaniment_start IS NULL)),
            CHECK (accompaniment_id IS NOT NULL OR enabled = 0)
        )''')
        self.connection.execute('''CREATE TABLE IF NOT EXISTS draft_heads (
            program TEXT PRIMARY KEY,
            revision_id INTEGER NOT NULL REFERENCES draft_revisions(id)
        )''')

    def get_head(self, program: str) -> DraftRevision | None:
        row = self.connection.execute('''SELECT revisions.* FROM draft_heads AS heads
            JOIN draft_revisions AS revisions ON revisions.id = heads.revision_id
            WHERE heads.program = ?''', (program,)).fetchone()
        return _revision(row) if row is not None else None

    def get_revision(self, revision_id: int) -> DraftRevision:
        row = self.connection.execute('SELECT * FROM draft_revisions WHERE id = ?', (revision_id,)).fetchone()
        if row is None:
            raise RevisionNotFound(f'没有正式修订 #{revision_id}')
        return _revision(row)

    def check_seen(self, program: str, seen: int | None) -> DraftRevision | None:
        current = self.get_head(program)
        current_id = current.id if current else None
        if seen != current_id:
            raise DraftConflict(current)
        return current

    def save_next(self, program: str, seen: int | None, layout: TrackLayout) -> DraftRevision:
        with atomic_write(self.connection):
            self.check_seen(program, seen)
            bed = layout.accompaniment
            result = self.connection.execute('''INSERT INTO draft_revisions
                (program, voice_id, voice_start, accompaniment_id, accompaniment_start, enabled)
                VALUES (?, ?, ?, ?, ?, ?)''', (program, layout.voice.take_id, layout.voice.start,
                bed.take_id if bed else None, bed.start if bed else None, layout.accompaniment_enabled))
            revision_id = result.lastrowid
            self.connection.execute('''INSERT INTO draft_heads(program, revision_id) VALUES (?, ?)
                ON CONFLICT(program) DO UPDATE SET revision_id = excluded.revision_id''',
                (program, revision_id))
            return DraftRevision(revision_id, program, layout)


def _revision(row):
    voice = TrackPlacement(row['voice_id'], row['voice_start'])
    bed = None
    if row['accompaniment_id'] is not None:
        bed = TrackPlacement(row['accompaniment_id'], row['accompaniment_start'])
    return DraftRevision(row['id'], row['program'], TrackLayout(voice, bed, bool(row['enabled'])))

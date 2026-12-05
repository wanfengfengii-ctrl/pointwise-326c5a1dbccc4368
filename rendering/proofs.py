from dataclasses import asdict, dataclass
import json
import sqlite3

from arrangement.revisions import RevisionStore
from recordings.catalog import TakeCatalog
from recordings.pcm import encode_pcm_wav
from rendering.mix import render_mix
from workbench_db import atomic_write


@dataclass(frozen=True)
class ProofTrack:
    take_id: int
    source: str
    start: int
    length: int
    enabled: bool


@dataclass(frozen=True)
class MixProof:
    id: int
    revision_id: int
    program: str
    voice: ProofTrack
    accompaniment: ProofTrack | None
    wav: bytes
    clipped_positions: tuple[int, ...]


class ProofNotFound(LookupError):
    pass


class ProofStore:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def ensure_schema(self):
        self.connection.execute('''CREATE TABLE IF NOT EXISTS mix_proofs (
            id INTEGER PRIMARY KEY,
            revision_id INTEGER NOT NULL UNIQUE REFERENCES draft_revisions(id),
            program TEXT NOT NULL,
            voice TEXT NOT NULL,
            accompaniment TEXT,
            wav BLOB NOT NULL,
            clipped_positions TEXT NOT NULL
        )''')

    def get(self, proof_id: int) -> MixProof:
        row = self.connection.execute('SELECT * FROM mix_proofs WHERE id = ?', (proof_id,)).fetchone()
        if row is None:
            raise ProofNotFound(f'没有固定稿 #{proof_id}')
        return _proof(row)

    def get_for_revision(self, revision_id: int) -> MixProof | None:
        row = self.connection.execute('SELECT * FROM mix_proofs WHERE revision_id = ?', (revision_id,)).fetchone()
        return _proof(row) if row is not None else None

    def add(self, revision_id: int, program: str, voice: ProofTrack, accompaniment: ProofTrack | None,
            wav: bytes, clipped_positions: tuple[int, ...]) -> MixProof:
        with atomic_write(self.connection):
            self.connection.execute('''INSERT INTO mix_proofs
                (revision_id, program, voice, accompaniment, wav, clipped_positions)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(revision_id) DO NOTHING''',
                (revision_id, program, json.dumps(asdict(voice)),
                 json.dumps(asdict(accompaniment)) if accompaniment else None, wav,
                 json.dumps(clipped_positions)))
            return self.get_for_revision(revision_id)

    def list_proofs(self) -> list[MixProof]:
        return [_proof(row) for row in self.connection.execute('SELECT * FROM mix_proofs ORDER BY id DESC')]


def _proof(row):
    bed = ProofTrack(**json.loads(row['accompaniment'])) if row['accompaniment'] is not None else None
    return MixProof(row['id'], row['revision_id'], row['program'], ProofTrack(**json.loads(row['voice'])),
                    bed, row['wav'], tuple(json.loads(row['clipped_positions'])))


def freeze_proof(proofs: ProofStore, revisions: RevisionStore, catalog: TakeCatalog,
                 revision_id: int) -> MixProof:
    existing = proofs.get_for_revision(revision_id)
    if existing is not None:
        return existing
    revision = revisions.get_revision(revision_id)
    layout = revision.layout
    voice = catalog.get(layout.voice.take_id)
    bed_slot = layout.accompaniment
    bed = catalog.get(bed_slot.take_id) if bed_slot else None
    mixed = render_mix(layout, voice.samples, bed.samples if bed else ())
    voice_track = ProofTrack(voice.id, voice.source, layout.voice.start, voice.length, True)
    bed_track = None
    if bed:
        bed_track = ProofTrack(bed.id, bed.source, bed_slot.start, bed.length, layout.accompaniment_enabled)
    return proofs.add(revision.id, revision.program, voice_track, bed_track,
                      encode_pcm_wav(mixed.samples), mixed.clipped_positions)

from dataclasses import dataclass
import sqlite3

from delivery.manifest import DeliveryManifest, decode_manifest, encode_manifest


@dataclass(frozen=True)
class IssuedMix:
    id: int
    wav: bytes
    manifest: DeliveryManifest


class IssueNotFound(LookupError):
    pass


class IssueArchive:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def ensure_schema(self):
        self.connection.execute('''CREATE TABLE IF NOT EXISTS issued_mixes (
            id INTEGER PRIMARY KEY,
            wav BLOB NOT NULL,
            manifest TEXT NOT NULL
        )''')

    def insert(self, wav: bytes, manifest: DeliveryManifest) -> IssuedMix:
        cursor = self.connection.execute('INSERT INTO issued_mixes(wav, manifest) VALUES (?, ?)',
                                         (wav, encode_manifest(manifest)))
        return IssuedMix(cursor.lastrowid, wav, manifest)

    def get(self, issue_id: int) -> IssuedMix:
        row = self.connection.execute('SELECT * FROM issued_mixes WHERE id = ?', (issue_id,)).fetchone()
        if row is None:
            raise IssueNotFound(f'没有交片 #{issue_id}')
        return IssuedMix(row['id'], row['wav'], decode_manifest(row['manifest']))

    def list_ids(self) -> list[int]:
        return [row['id'] for row in self.connection.execute('SELECT id FROM issued_mixes ORDER BY id DESC')]

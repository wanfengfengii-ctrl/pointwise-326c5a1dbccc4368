from dataclasses import dataclass
import sqlite3

from rendering.proofs import ProofStore
from workbench_db import atomic_write


@dataclass(frozen=True)
class ReviewDecision:
    id: int
    proof_id: int
    kind: str
    note: str


class InvalidDecision(ValueError):
    pass


class DecisionStore:
    def __init__(self, connection: sqlite3.Connection):
        self.connection = connection

    def ensure_schema(self):
        self.connection.execute('''CREATE TABLE IF NOT EXISTS review_decisions (
            id INTEGER PRIMARY KEY,
            proof_id INTEGER NOT NULL UNIQUE REFERENCES mix_proofs(id),
            kind TEXT NOT NULL CHECK(kind IN ('approve', 'return')),
            note TEXT NOT NULL,
            CHECK(kind != 'return' OR length(note) > 0)
        )''')

    def get(self, decision_id: int) -> ReviewDecision | None:
        row = self.connection.execute('SELECT * FROM review_decisions WHERE id = ?', (decision_id,)).fetchone()
        return ReviewDecision(**dict(row)) if row is not None else None

    def get_for_proof(self, proof_id: int) -> ReviewDecision | None:
        row = self.connection.execute('SELECT * FROM review_decisions WHERE proof_id = ?', (proof_id,)).fetchone()
        return ReviewDecision(**dict(row)) if row is not None else None

    def record_first(self, proof_id: int, kind: str, note: str) -> ReviewDecision:
        with atomic_write(self.connection):
            self.connection.execute('''INSERT INTO review_decisions(proof_id, kind, note) VALUES (?, ?, ?)
                ON CONFLICT(proof_id) DO NOTHING''', (proof_id, kind, note))
            return self.get_for_proof(proof_id)


def record_decision(decisions: DecisionStore, proofs: ProofStore,
                    proof_id: int, kind: str, note: str) -> ReviewDecision:
    with atomic_write(decisions.connection):
        proofs.get(proof_id)
        previous = decisions.get_for_proof(proof_id)
        if previous is not None:
            return previous
        if kind not in ('approve', 'return'):
            raise InvalidDecision('请选择通过或退改')
        note = note.strip()
        if kind == 'return' and not note:
            raise InvalidDecision('退改须填写意见')
        return decisions.record_first(proof_id, kind, note)

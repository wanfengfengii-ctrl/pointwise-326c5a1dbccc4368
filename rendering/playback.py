from dataclasses import dataclass

from rendering.proofs import ProofStore


@dataclass(frozen=True)
class ProofPlayback:
    proof_id: int
    wav: bytes
    clipped_positions: tuple[int, ...]


def play_proof(store: ProofStore, proof_id: int) -> ProofPlayback:
    proof = store.get(proof_id)
    return ProofPlayback(proof.id, proof.wav, proof.clipped_positions)

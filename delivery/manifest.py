from dataclasses import asdict, dataclass
import json

from rendering.proofs import MixProof, ProofTrack
from review.decisions import ReviewDecision


@dataclass(frozen=True)
class DeliveryManifest:
    program: str
    revision_id: int
    proof_id: int
    approval_id: int
    approval_note: str
    voice: ProofTrack
    accompaniment: ProofTrack | None


def create_manifest(proof: MixProof, approval: ReviewDecision) -> DeliveryManifest:
    return DeliveryManifest(proof.program, proof.revision_id, proof.id, approval.id, approval.note,
                            proof.voice, proof.accompaniment)


def encode_manifest(manifest: DeliveryManifest) -> str:
    return json.dumps(asdict(manifest), ensure_ascii=False, sort_keys=True)


def decode_manifest(encoded: str) -> DeliveryManifest:
    fields = json.loads(encoded)
    fields['voice'] = ProofTrack(**fields['voice'])
    if fields['accompaniment'] is not None:
        fields['accompaniment'] = ProofTrack(**fields['accompaniment'])
    return DeliveryManifest(**fields)

from dataclasses import dataclass

from rendering.proofs import MixProof, ProofStore
from review.decisions import DecisionStore, ReviewDecision


@dataclass(frozen=True)
class ReviewItem:
    proof: MixProof
    decision: ReviewDecision | None

    @property
    def status(self):
        if self.decision is None:
            return '待审'
        if self.decision.kind == 'approve':
            return '已通过'
        return '已退改'


def list_review_items(proofs: ProofStore, decisions: DecisionStore) -> list[ReviewItem]:
    return [ReviewItem(proof, decisions.get_for_proof(proof.id)) for proof in proofs.list_proofs()]


def get_review_item(proofs: ProofStore, decisions: DecisionStore, proof_id: int) -> ReviewItem:
    return ReviewItem(proofs.get(proof_id), decisions.get_for_proof(proof_id))

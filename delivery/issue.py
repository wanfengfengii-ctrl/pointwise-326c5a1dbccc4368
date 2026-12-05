from delivery.archive import IssueArchive, IssuedMix
from delivery.manifest import create_manifest
from rendering.proofs import ProofStore
from review.decisions import DecisionStore
from review.eligibility import require_approval
from workbench_db import atomic_write


def issue_mix(archive: IssueArchive, proofs: ProofStore, decisions: DecisionStore,
              proof_id: int, approval_id: int | None) -> IssuedMix:
    with atomic_write(archive.connection):
        proof = proofs.get(proof_id)
        approval = require_approval(decisions, proof.id, approval_id)
        manifest = create_manifest(proof, approval)
        return archive.insert(proof.wav, manifest)

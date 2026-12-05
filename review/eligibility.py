from review.decisions import DecisionStore, ReviewDecision


class ApprovalRequired(Exception):
    pass


def require_approval(decisions: DecisionStore, proof_id: int, approval_id: int | None) -> ReviewDecision:
    if approval_id is None:
        raise ApprovalRequired('欠审：请提交本固定稿的通过号')
    decision = decisions.get(approval_id)
    if decision is None:
        raise ApprovalRequired('欠审：核准号未登记')
    if decision.proof_id != proof_id:
        raise ApprovalRequired('串稿：核准号属于另一份固定稿')
    if decision.kind != 'approve':
        raise ApprovalRequired('退改稿不能签发')
    return decision

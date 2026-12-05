from rendering.playback import play_proof
from rendering.workbench import render_proof_player
from review.decisions import InvalidDecision, record_decision
from review.queue import get_review_item, list_review_items
from workbench_web import draft_url, page, redirect, text


def render_review_queue(proofs, decisions):
    items = list_review_items(proofs, decisions)
    rows = ''.join(f'<li><a href="/reviews/{item.proof.id}">固定稿 #{item.proof.id}</a> '
                   f'· {text(item.proof.program)} · {item.status}</li>' for item in items)
    return page('整稿校样', f'<ul>{rows}</ul>' if rows else '<p>还没有送审的固定稿。</p>')


def render_review_page(proofs, decisions, proof_id, *, message='', status=200):
    item = get_review_item(proofs, decisions, proof_id)
    player = render_proof_player(play_proof(proofs, proof_id))
    notice = f'<p role="alert">{text(message)}</p>' if message else ''
    decision = item.decision
    if decision is None:
        outcome = f'''<form action="/reviews/{proof_id}" method="post">
<label>意见 <textarea name="note" rows="3"></textarea></label>
<button name="kind" value="approve">通过整稿</button>
<button name="kind" value="return">退改</button></form>'''
    else:
        label = '核准' if decision.kind == 'approve' else '决定'
        outcome = (f'<section data-decision-id="{decision.id}"><h2>{item.status}</h2>'
                   f'<p>{label} #{decision.id} · 所审固定稿 #{proof_id}</p>'
                   f'<p>{text(decision.note)}</p></section>')
        if decision.kind == 'approve':
            outcome += f'<p><a href="/issue?proof={proof_id}&amp;approval={decision.id}">用此核准交片</a></p>'
    links = (f'<p><a href="/proofs/{proof_id}">固定稿详情</a> '
             f'<a href="{text(draft_url(item.proof.program))}">返回工作稿</a></p>')
    return page(f'校样固定稿 #{proof_id}', notice + player + outcome + links, status)


def submit_review_form(proofs, decisions, proof_id, form):
    try:
        record_decision(decisions, proofs, proof_id, form.get('kind', ''), form.get('note', ''))
    except InvalidDecision as exc:
        return render_review_page(proofs, decisions, proof_id, message=str(exc), status=422)
    return redirect(f'/reviews/{proof_id}')

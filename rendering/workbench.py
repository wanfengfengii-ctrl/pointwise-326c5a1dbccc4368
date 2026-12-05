from rendering.playback import play_proof
from rendering.proofs import freeze_proof
from workbench_web import InvalidForm, audio_player, error_page, form_number, page, redirect, text, wav_response


def submit_proof_form(proofs, revisions, catalog, form):
    try:
        revision_id = form_number(form, 'revision')
    except InvalidForm as exc:
        return error_page(422, str(exc))
    proof = freeze_proof(proofs, revisions, catalog, revision_id)
    return redirect(f'/proofs/{proof.id}')


def render_proof_player(playback):
    proof_id = playback.proof_id
    clipped = ', '.join(str(position) for position in playback.clipped_positions)
    player = audio_player(f'/proofs/{proof_id}/audio', '固定整稿试听')
    return f'{player}<p>削顶位置 <span id="clipped-positions">{clipped or "无"}</span></p>'


def render_proof_tracks(voice, accompaniment):
    tracks = []
    for label, track in (('原声', voice), ('伴声', accompaniment)):
        if track is None:
            tracks.append(f'<li>{label}未铺</li>')
            continue
        state = '启用' if track.enabled else '关闭'
        tracks.append(f'<li>{label} <a href="/sources/{track.take_id}">录段 #{track.take_id}</a> '
                      f'{text(track.source)} · 起点 {track.start} · {track.length} 样值 · {state}</li>')
    return '<ul>' + ''.join(tracks) + '</ul>'


def render_proof_page(proofs, proof_id):
    proof = proofs.get(proof_id)
    return page(f'固定稿 #{proof_id}', f'<p>节目 {text(proof.program)} · '
                f'<a href="/revisions/{proof.revision_id}">正式修订 #{proof.revision_id}</a></p>'
                + render_proof_player(play_proof(proofs, proof_id))
                + render_proof_tracks(proof.voice, proof.accompaniment)
                + f'<p><a href="/reviews/{proof_id}">办理整稿校样</a></p>')


def proof_audio_response(proofs, proof_id):
    return wav_response(play_proof(proofs, proof_id).wav)

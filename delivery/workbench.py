from delivery.issue import issue_mix
from delivery.playback import lookup_issued_mix, play_issued_mix
from rendering.workbench import render_proof_tracks
from review.eligibility import ApprovalRequired
from recordings.pcm import decode_pcm_wav
from workbench_web import InvalidForm, audio_player, form_number, page, redirect, text, wav_response


def _issue_summary_rows(archive):
    rows = []
    for number in archive.list_ids():
        try:
            issued = archive.get(number)
        except IssueNotFound:
            continue
        sample_count = len(decode_pcm_wav(issued.wav))
        rows.append(
            f'<li><a href="/issues/{number}">交片 #{number}</a> · '
            f'节目 {text(issued.manifest.program)} · {sample_count} 样值</li>')
    return ''.join(rows)


def render_issue_page(archive, proof='', approval='', *, message='', status=200):
    notice = f'<p role="alert">{text(message)}</p>' if message else ''
    rows = _issue_summary_rows(archive)
    archive_list = f'<ul>{rows}</ul>' if rows else '<p>尚无签存交片。</p>'
    form = f'''<section><form action="/issue" method="post">
<label>固定稿号 <input name="proof" inputmode="numeric" value="{text(proof)}" required></label>
<label>核准号 <input name="approval" inputmode="numeric" value="{text(approval)}"></label>
<button>签发交片</button></form></section>'''
    patch_form = '''<section id="patch-form"><h2>等长换版补片</h2>
<form action="/issue/patch" method="get">
<label>旧交片原号 <input name="old" inputmode="numeric" placeholder="例如 1" required></label>
<label>新交片原号 <input name="new" inputmode="numeric" placeholder="例如 2" required></label>
<button>下载补片文件</button></form>
<p>两份须是同节目、同样值数的不同已签交片。补片只含变更声音、两版原号与校验依据，
交给独立接班机在 <code>POST /handoff/patch</code> 载入；馆台停机不影响接班机办理。</p></section>'''
    return page('交片', notice + form + patch_form + '<h2>按号领取</h2>' + archive_list, status)


def submit_issue_form(archive, proofs, decisions, form):
    proof = form.get('proof', '')
    approval = form.get('approval', '')
    try:
        issued = issue_mix(archive, proofs, decisions, form_number(form, 'proof'),
                           form_number(form, 'approval', optional=True))
    except InvalidForm as exc:
        return render_issue_page(archive, proof, approval, message=str(exc), status=422)
    except ApprovalRequired as exc:
        return render_issue_page(archive, proof, approval, message=str(exc), status=409)
    return redirect(f'/issues/{issued.id}')


def render_issued_mix_page(archive, issue_id):
    manifest = lookup_issued_mix(archive, issue_id).manifest
    player = audio_player(f'/issues/{issue_id}/audio', '签存交片播放')
    evidence = (f'<section><h2>签存依据</h2><p>节目 {text(manifest.program)} · '
                f'<a href="/revisions/{manifest.revision_id}">正式修订 #{manifest.revision_id}</a> · '
                f'<a href="/proofs/{manifest.proof_id}">固定稿 #{manifest.proof_id}</a> · '
                f'<a href="/reviews/{manifest.proof_id}">核准 #{manifest.approval_id}</a></p>'
                f'<p>{text(manifest.approval_note)}</p>'
                + render_proof_tracks(manifest.voice, manifest.accompaniment) + '</section>')
    return page(f'交片 #{issue_id}', player + evidence)


def issued_audio_response(archive, issue_id):
    return wav_response(play_issued_mix(archive, issue_id))

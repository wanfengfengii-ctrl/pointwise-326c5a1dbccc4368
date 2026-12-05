from arrangement.drafts import DraftCommand, save_draft, set_accompaniment_enabled
from arrangement.revisions import DraftConflict
from arrangement.tracks import TrackInputError, TrackLayout, TrackPlacement
from workbench_web import InvalidForm, draft_url, error_page, form_number, form_switch, page, redirect, text


def _options(takes, selected, empty):
    options = [f'<option value="">{text(empty)}</option>']
    for take in takes:
        mark = ' selected' if take.id == selected else ''
        options.append(f'<option value="{take.id}"{mark}>#{take.id} {text(take.source)} · {take.length} 样值</option>')
    return ''.join(options)


def _track_summary(revision, catalog):
    layout = revision.layout
    entries = []
    for label, slot, turned_on in (('原声', layout.voice, True),
                                   ('伴声', layout.accompaniment, layout.accompaniment_enabled)):
        if slot is None:
            entries.append(f'<li>{label}未铺</li>')
            continue
        take = catalog.get(slot.take_id)
        state = '启用' if turned_on else '关闭'
        entries.append(f'<li>{label} <a href="/sources/{take.id}">录段 #{take.id}</a> '
                       f'{text(take.source)} · 起点 {slot.start} · {take.length} 样值 · {state}</li>')
    return '<ul>' + ''.join(entries) + '</ul>'


def _proof_form(revision):
    return f'''<form action="/proofs" method="post">
<input type="hidden" name="revision" value="{revision.id}">
<button>固定该修订并试听</button></form>'''


def render_draft_page(store, catalog, program, *, message='', status=200):
    if not program:
        return error_page(422, '请从录段目录选择节目')
    revision = store.get_head(program)
    seen = revision.id if revision else ''
    layout = revision.layout if revision else None
    voice = layout.voice if layout else None
    bed = layout.accompaniment if layout else None
    takes = catalog.list_for_program(program)
    voice_options = _options(takes, voice.take_id if voice else None, '选择原声')
    bed_options = _options(takes, bed.take_id if bed else None, '无伴声')
    selected_off = ' selected' if layout and bed and not layout.accompaniment_enabled else ''
    notice = f'<p role="alert">{text(message)}</p>' if message else ''
    head = '<p>尚无现稿</p>'
    if revision:
        head = (f'<section><h2>现稿修订 #{seen}</h2>{_track_summary(revision, catalog)}'
                f'<p><a href="/revisions/{seen}">查看此正式修订</a></p>{_proof_form(revision)}</section>')
    edit = f'''<section><h2>整段铺轨</h2><form action="/draft" method="post">
<input type="hidden" name="program" value="{text(program)}">
<input type="hidden" name="seen" value="{seen}">
<label>原声 <select name="voice_id" required>{voice_options}</select></label>
<label>原声起点 <input type="number" min="0" step="1" name="voice_start" value="{voice.start if voice else 0}" required></label>
<label>伴声 <select name="accompaniment_id">{bed_options}</select></label>
<label>伴声起点 <input type="number" min="0" step="1" name="accompaniment_start" value="{bed.start if bed else 0}" required></label>
<label>已选伴声状态 <select name="enabled"><option value="1">启用</option><option value="0"{selected_off}>关闭</option></select></label>
<button>保存正式修订</button></form></section>'''
    toggle = ''
    if bed:
        next_value = int(not layout.accompaniment_enabled)
        action = '恢复伴声' if next_value else '关闭伴声'
        toggle = f'''<form action="/accompaniment" method="post">
<input type="hidden" name="program" value="{text(program)}">
<input type="hidden" name="seen" value="{seen}">
<button name="enabled" value="{next_value}">{action}</button></form>'''
    return page(f'{program} 工作稿', notice + head + toggle + edit, status)


def render_revision_page(store, catalog, revision_id):
    revision = store.get_revision(revision_id)
    return page(f'正式修订 #{revision_id}', f'<p>节目 {text(revision.program)}</p>'
                + _track_summary(revision, catalog) + _proof_form(revision)
                + f'<p><a href="{text(draft_url(revision.program))}">返回工作稿</a></p>')


def submit_draft_form(store, catalog, form):
    program = form.get('program', '').strip()
    try:
        seen = form_number(form, 'seen', optional=True)
        voice = TrackPlacement(form_number(form, 'voice_id'), form_number(form, 'voice_start', minimum=0))
        bed_id = form_number(form, 'accompaniment_id', optional=True)
        bed_start = form_number(form, 'accompaniment_start', minimum=0, optional=True)
        enabled = form_switch(form)
        if bed_id is not None and bed_start is None:
            raise InvalidForm('已选伴声须填写采样起点')
        bed = TrackPlacement(bed_id, bed_start) if bed_id is not None else None
        layout = TrackLayout(voice, bed, enabled and bed is not None)
        revision = save_draft(store, catalog, DraftCommand(program, seen, layout))
    except DraftConflict as exc:
        return render_draft_page(store, catalog, program, message=str(exc), status=409)
    except (InvalidForm, TrackInputError) as exc:
        return render_draft_page(store, catalog, program, message=str(exc), status=422)
    return redirect(f'/revisions/{revision.id}')


def submit_accompaniment_form(store, catalog, form):
    program = form.get('program', '').strip()
    try:
        seen = form_number(form, 'seen', optional=True)
        revision = set_accompaniment_enabled(store, catalog, program, seen, form_switch(form))
    except DraftConflict as exc:
        return render_draft_page(store, catalog, program, message=str(exc), status=409)
    except (InvalidForm, TrackInputError) as exc:
        return render_draft_page(store, catalog, program, message=str(exc), status=422)
    return redirect(f'/revisions/{revision.id}')

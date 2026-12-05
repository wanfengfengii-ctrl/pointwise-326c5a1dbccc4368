from email import policy
from email.parser import BytesParser
from urllib.parse import urlencode

from recordings.audition import audition_source
from recordings.intake import InvalidSource, register_take
from workbench_web import audio_player, draft_url, error_page, page, redirect, text, wav_response


def render_recordings_page(catalog, selected=None):
    programs = [selected] if selected else catalog.list_programs()
    sections = []
    for program in programs:
        items = []
        for take in catalog.list_for_program(program):
            items.append(f'<li data-take-id="{take.id}"><a href="/sources/{take.id}">录段 #{take.id}</a> '
                         f'{text(take.source)} · {take.length} 样值</li>')
        rows = ''.join(items) or '<li>尚无录段</li>'
        sections.append(f'<section><h2>{text(program)}</h2><a href="{text(draft_url(program))}">打开工作稿</a>'
                        f'<ul>{rows}</ul></section>')
    upload = f'''<section><h2>登记原录</h2>
<form action="/recordings" method="post" enctype="multipart/form-data">
<label>节目号 <input name="program" value="{text(selected or '')}" required></label>
<label>来源 <input name="source" required></label>
<label>原录 WAV <input type="file" name="wav" accept=".wav,audio/wav" required></label>
<button>登记录段</button></form></section>'''
    return page('录段', upload + ''.join(sections))


def _upload_fields(content_type, body):
    if not content_type.lower().startswith('multipart/form-data;'):
        raise InvalidSource('请使用录段上传表单')
    if '\r' in content_type or '\n' in content_type:
        raise InvalidSource('无法读取上传格式')
    message = BytesParser(policy=policy.default).parsebytes(
        b'Content-Type: ' + content_type.encode('ascii') + b'\r\nMIME-Version: 1.0\r\n\r\n' + body)
    if not message.is_multipart() or message.defects:
        raise InvalidSource('上传内容不完整')
    fields = {}
    required = {'program', 'source', 'wav'}
    for part in message.iter_parts():
        name = part.get_param('name', header='content-disposition')
        if name not in required:
            continue
        if name in fields or part.is_multipart() or part.defects:
            raise InvalidSource('上传字段无效或重复')
        content = part.get_payload(decode=True)
        if content is None or part.defects:
            raise InvalidSource('上传字段不完整')
        fields[name] = content
    if fields.keys() != required:
        raise InvalidSource('节目、来源和录段文件必填')
    return fields['program'].decode('utf-8'), fields['source'].decode('utf-8'), fields['wav']


def submit_recording_form(catalog, content_type, body):
    try:
        program, source, wav = _upload_fields(content_type, body)
        receipt = register_take(catalog, program, source, wav)
    except UnicodeError:
        return error_page(422, '节目号和来源须使用 UTF-8')
    except InvalidSource as exc:
        return error_page(422, str(exc))
    return redirect(f'/sources/{receipt.take_id}')


def render_source_page(catalog, take_id):
    source = audition_source(catalog, take_id)
    player = audio_player(f'/sources/{take_id}/audio', '原录试听')
    catalog_url = '/recordings?' + urlencode({'program': source.program})
    return page(f'录段 #{take_id}',
                f'<p>节目 {text(source.program)} · 来源 {text(source.source)}</p>'
                f'<p>{source.length} 样值 · {source.sample_rate} Hz</p>{player}'
                f'<p><a href="{text(catalog_url)}">返回本节目录段</a></p>')


def source_audio_response(catalog, take_id):
    return wav_response(audition_source(catalog, take_id).wav)

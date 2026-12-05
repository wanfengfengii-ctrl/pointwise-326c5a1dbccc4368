from dataclasses import dataclass
from html import escape
import re
from urllib.parse import urlencode


@dataclass(frozen=True)
class Response:
    status: int
    body: bytes
    content_type: str = 'text/html; charset=utf-8'
    headers: tuple[tuple[str, str], ...] = ()


class InvalidForm(ValueError):
    pass


def text(value):
    return escape(str(value), quote=True)


def draft_url(program):
    return '/draft?' + urlencode({'program': program})


def page(title, content, status=200):
    html = f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{text(title)} · 槐声工坊</title>
<style>
:root {{ color-scheme: light; font-family: system-ui, sans-serif; background: #f5f3ed; color: #242520; }}
body {{ margin: 0; }} nav, main {{ max-width: 52rem; margin: auto; padding: 1.1rem; }}
nav {{ display: flex; flex-wrap: wrap; gap: 1rem; border-bottom: 1px solid #cbc9bb; }}
a {{ color: #245746; }} h1 {{ font-size: clamp(1.6rem, 4vw, 2.4rem); }}
section, article {{ margin: 1rem 0; padding: 1rem; background: #fffef9; border: 1px solid #dedace; border-radius: .5rem; }}
label {{ display: block; margin: .65rem 0; }} input, textarea, select, button {{ font: inherit; }}
input, textarea, select {{ max-width: 100%; }} button {{ padding: .4rem .75rem; cursor: pointer; }}
audio {{ display: block; max-width: 100%; margin: .6rem 0; }}
[role=alert] {{ color: #8b291a; }} li {{ margin-bottom: .4rem; overflow-wrap: anywhere; }}
</style></head><body><nav aria-label="工作台">
<a href="/">槐声工坊</a><a href="/recordings">录段</a>
<a href="/reviews">整稿校样</a><a href="/issue">交片</a>
</nav><main><h1>{text(title)}</h1>{content}</main></body></html>'''
    return Response(status, html.encode('utf-8'))


def error_page(status, message):
    return page('办理未完成', f'<p role="alert">{text(message)}</p>', status)


def redirect(location):
    return Response(303, b'', headers=(('Location', location),))


def wav_response(wav):
    return Response(200, wav, 'audio/wav', (('Accept-Ranges', 'bytes'),))


def audio_player(url, label):
    return f'<audio controls preload="metadata" aria-label="{text(label)}" src="{text(url)}"></audio>'


def form_number(form, field, *, minimum=1, optional=False):
    value = form.get(field, '')
    if value == '' and optional:
        return None
    if not re.fullmatch(r'[0-9]+', value):
        raise InvalidForm(f'{field} 须为整数')
    digits = value.lstrip('0') or '0'
    if len(digits) > 19:
        raise InvalidForm(f'{field} 超出范围')
    number = int(digits)
    if not minimum <= number <= 2**63 - 1:
        raise InvalidForm(f'{field} 超出范围')
    return number


def form_switch(form):
    value = form.get('enabled')
    if value not in ('0', '1'):
        raise InvalidForm('请选择启用或关闭伴声')
    return value == '1'

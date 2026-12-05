"""独立的配音接班机：领入整片、载入补片、切版、领听与交还。

接班机使用自己的 SQLite 库（与馆台 ``delivery.server`` 的库分开），
只持久保有一个整片槽（恰好 N 个 8 位 PCM 样值）和一个补片槽
（至多 K 个额外样值）。补片只携带变更样值，切版后旧听单仍可凭
换版位置与补片槽里的反向样值重建领出时的整片 WAV；每张听单的
``/listen/{id}/audio`` 地址固定，重开服务后照旧兑现。

网页入口：
    GET  /                       在用版、待切补片与占用补片位的旧听单
    GET  /audio                  当前在用整片的普通整取（初装核对用）
    POST /handoff/patch          multipart 字段 patch，载入馆台下载的补片
    POST /handoff/switch         表单 new=目的交片原号，确认切版
    POST /handoff/listen          领当前在用版听单，303 到 /listen/{id}
    GET  /listen/{id}            听单页（展示领到的交片原号与固定地址）
    GET  /listen/{id}/audio     听单 WAV（支持单段 Range，206/416）
    POST /listen/{id}/return     交还听单，原址停止供音
"""

import argparse
from contextlib import closing
from email import policy
from email.parser import BytesParser
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import hashlib
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs, urlsplit

from arrangement.drafts import DraftCommand, save_draft
from arrangement.tracks import TrackLayout, TrackPlacement
from delivery.issue import issue_mix
from delivery.server import MAX_REQUEST_BYTES, _Handler, _audio_range, _form, open_workbench
from handoff_patch import (PatchFormatError, PatchVerificationError, apply_changes,
                           parse_patch_file)
from recordings.intake import register_take
from recordings.pcm import decode_pcm_wav, encode_pcm_wav
from rendering.proofs import freeze_proof
from review.decisions import record_decision
from seed_demo import seed_workbench
from workbench_db import atomic_write, connect_database
from workbench_web import (InvalidForm, Response, audio_player, error_page, form_number,
                           redirect, text, wav_response)


ORDER_PATH = re.compile(r'^/listen/([1-9][0-9]{0,18})(/audio)?$')
LISTEN_RETURN_PATH = re.compile(r'^/listen/([1-9][0-9]{0,18})/return$')


class StationError(Exception):
    """带 HTTP 状态码的接班机业务拒绝。"""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status
        self.message = message


def ensure_station_schema(connection):
    """创建补片轮次与听单表（非声音的身份、位置与记录信息）。"""
    connection.execute('''CREATE TABLE IF NOT EXISTS patch_rounds (
        id INTEGER PRIMARY KEY,
        round_no INTEGER NOT NULL UNIQUE,
        program TEXT NOT NULL,
        old_issue INTEGER NOT NULL CHECK(old_issue > 0),
        new_issue INTEGER NOT NULL CHECK(new_issue > 0),
        sample_count INTEGER NOT NULL CHECK(sample_count > 0),
        positions TEXT NOT NULL,
        old_pcm_sha256 TEXT NOT NULL,
        new_pcm_sha256 TEXT NOT NULL,
        new_wav_sha256 TEXT NOT NULL,
        digest TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('loaded', 'switched')),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        switched_at TEXT
    )''')
    connection.execute('''CREATE TABLE IF NOT EXISTS listen_orders (
        id INTEGER PRIMARY KEY,
        issue_id INTEGER NOT NULL CHECK(issue_id > 0),
        program TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active', 'returned')),
        created_at TEXT NOT NULL DEFAULT (datetime('now')),
        returned_at TEXT
    )''')
    connection.execute('CREATE INDEX IF NOT EXISTS listen_orders_status_issue '
                       'ON listen_orders(status, issue_id)')
    connection.execute('CREATE INDEX IF NOT EXISTS patch_rounds_status ON patch_rounds(status, id)')


def install(connection, program, issue_id, wav, capacity):
    if not program.strip() or issue_id < 1 or capacity < 0:
        raise ValueError('须提供节目、正整数交片号及非负补片位容量')
    pcm = bytes(value + 128 for value in decode_pcm_wav(wav))
    with atomic_write(connection):
        connection.execute('''CREATE TABLE IF NOT EXISTS audio_bay (
            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
            program TEXT NOT NULL,
            issue_id INTEGER NOT NULL CHECK(issue_id > 0),
            sample_count INTEGER NOT NULL CHECK(sample_count > 0),
            capacity INTEGER NOT NULL CHECK(capacity >= 0),
            full_pcm BLOB NOT NULL CHECK(typeof(full_pcm) = 'blob' AND length(full_pcm) = sample_count),
            spare_pcm BLOB NOT NULL DEFAULT X'' CHECK(typeof(spare_pcm) = 'blob' AND length(spare_pcm) <= capacity)
        )''')
        ensure_station_schema(connection)
        if connection.execute('SELECT 1 FROM audio_bay').fetchone() is not None:
            raise ValueError('本机已有整片')
        connection.execute('''INSERT INTO audio_bay
            (singleton, program, issue_id, sample_count, capacity, full_pcm)
            VALUES (1, ?, ?, ?, ?, ?)''', (program.strip(), issue_id, len(pcm), capacity, pcm))


def read_bay(connection):
    row = connection.execute('SELECT * FROM audio_bay WHERE singleton = 1').fetchone()
    if row is None:
        raise ValueError('接班机尚未领入整片')
    return row


def measure(connection):
    row = read_bay(connection)
    return {'full_samples': len(row['full_pcm']), 'spare_samples': len(row['spare_pcm']),
            'sample_count': row['sample_count'], 'capacity': row['capacity']}


# ---------------------------------------------------------------------------
# 补片载入、切版与听单业务
# ---------------------------------------------------------------------------

def _order_row(connection, order_id):
    row = connection.execute('SELECT * FROM listen_orders WHERE id = ?', (order_id,)).fetchone()
    if row is None:
        raise StationError(404, f'没有听单 #{order_id}')
    return row


def load_patch_upload(connection, raw):
    """核验并暂存一份补片。成功返回新轮次 id；任何拒绝都不改写在用状态。"""
    patch = parse_patch_file(raw)  # 格式坏 -> PatchFormatError(400)；损坏 -> PatchVerificationError(409)
    ensure_station_schema(connection)
    with atomic_write(connection):
        bay = read_bay(connection)

        pending = connection.execute(
            "SELECT id FROM patch_rounds WHERE status = 'loaded' ORDER BY id DESC LIMIT 1").fetchone()
        if pending is not None:
            raise StationError(409, '本轮已有一份载入备妥的补片，请先切版；每轮只办一份补片')

        occupying = connection.execute(
            "SELECT COUNT(*) AS c FROM listen_orders WHERE status = 'active' AND issue_id <> ?",
            (bay['issue_id'],)).fetchone()['c']
        if occupying:
            raise StationError(409, (
                f'仍有 {occupying} 张上轮旧单（已领未还的旧版听单）占用补片位，'
                '须全部交还后才能载入下一份补片；在用版与已领听单保持原样'))

        if (patch.program != bay['program'] or patch.old_issue != bay['issue_id']
                or patch.sample_count != bay['sample_count']):
            raise StationError(409, (
                f'底版不符：补片旧版为交片 #{patch.old_issue}（节目 {patch.program}、'
                f'{patch.sample_count} 样值），本机在用为交片 #{bay["issue_id"]}'
                f'（节目 {bay["program"]}、{bay["sample_count"]} 样值）'))

        base_pcm = bytes(bay['full_pcm'])
        if hashlib.sha256(base_pcm).hexdigest() != patch.old_evidence.pcm_sha256:
            raise StationError(409, '底版声音校验依据不符：本机整片与补片所标旧版声音不一致')

        positions = patch.positions
        if len(positions) != len(patch.new_pcm):
            raise PatchVerificationError('补片变更声音数据不完整')
        if patch.change_count > bay['capacity']:
            raise StationError(409, (
                f'超容量：补片含 {patch.change_count} 个变更样值，'
                f'补片位至多持久保有 K={bay["capacity"]} 个额外样值'))

        # 用本机底版独立补成新片，逐项核对补片自带的校验依据。
        new_pcm = apply_changes(base_pcm, patch)
        if hashlib.sha256(new_pcm).hexdigest() != patch.new_evidence.pcm_sha256:
            raise PatchVerificationError('补片补成的新片样值与校验依据不符，补片可能已损坏')
        new_wav = encode_pcm_wav(value - 128 for value in new_pcm)
        if hashlib.sha256(new_wav).hexdigest() != patch.new_evidence.wav_sha256:
            raise PatchVerificationError('补片补成的新片 WAV 与校验依据不符，补片可能已损坏')
        base_wav = encode_pcm_wav(value - 128 for value in base_pcm)
        if hashlib.sha256(base_wav).hexdigest() != patch.old_evidence.wav_sha256:
            raise PatchVerificationError('底版 WAV 与补片校验依据不符')

        round_no = connection.execute(
            'SELECT COALESCE(MAX(round_no), 0) + 1 FROM patch_rounds').fetchone()[0]
        cursor = connection.execute('''INSERT INTO patch_rounds
            (round_no, program, old_issue, new_issue, sample_count, positions,
             old_pcm_sha256, new_pcm_sha256, new_wav_sha256, digest, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'loaded')''',
            (round_no, patch.program, patch.old_issue, patch.new_issue, patch.sample_count,
             json.dumps(list(positions)), patch.old_evidence.pcm_sha256,
             patch.new_evidence.pcm_sha256, patch.new_evidence.wav_sha256, patch.digest))
        # 暂存来件中能重新提供声音的载荷就放在唯一的补片槽，长度 <= K 由表约束兜底。
        connection.execute('UPDATE audio_bay SET spare_pcm = ? WHERE singleton = 1',
                           (bytes(patch.new_pcm),))
        return cursor.lastrowid


def switch_patch(connection, new_number):
    """把已载入的补片切为在用版；旧版被覆盖的样值转入补片槽供旧听单重建。"""
    ensure_station_schema(connection)
    with atomic_write(connection):
        bay = read_bay(connection)
        round_row = connection.execute(
            "SELECT * FROM patch_rounds WHERE status = 'loaded' ORDER BY id DESC LIMIT 1").fetchone()
        if round_row is None:
            raise StationError(409, '当前没有已载入、备妥待切的补片')
        if new_number != round_row['new_issue']:
            raise StationError(409, (
                f'切版号 #{new_number} 与所载入补片的目标交片原号 '
                f'#{round_row["new_issue"]} 不符'))

        positions = json.loads(round_row['positions'])
        staged_new = bytes(bay['spare_pcm'])
        base_pcm = bytes(bay['full_pcm'])
        if (round_row['old_issue'] != bay['issue_id']
                or round_row['sample_count'] != len(base_pcm)
                or len(staged_new) != len(positions)):
            raise StationError(409, '待切补片与本机底版状态不一致，请重新载入合格补片')

        new_full = bytearray(base_pcm)
        inverse = bytearray()
        for position, new_byte in zip(positions, staged_new):
            inverse.append(base_pcm[position])
            new_full[position] = new_byte
        new_pcm = bytes(new_full)
        if hashlib.sha256(new_pcm).hexdigest() != round_row['new_pcm_sha256']:
            raise StationError(409, '切版前复核新片校验失败，在用版与已领听单保持原样')

        # 只有仍有旧版未交还听单时，才需要把反向样值留在补片槽里。
        old_orders = connection.execute(
            "SELECT COUNT(*) AS c FROM listen_orders WHERE status = 'active' AND issue_id = ?",
            (round_row['old_issue'],)).fetchone()['c']
        spare_for_old = bytes(inverse) if old_orders > 0 else b''

        connection.execute('''UPDATE audio_bay
            SET issue_id = ?, full_pcm = ?, spare_pcm = ? WHERE singleton = 1''',
                           (round_row['new_issue'], new_pcm, spare_for_old))
        connection.execute(
            "UPDATE patch_rounds SET status = 'switched', switched_at = datetime('now') WHERE id = ?",
            (round_row['id'],))
        return round_row


def create_listen_order(connection):
    """按当前在用交片原号领一张固定地址听单。"""
    ensure_station_schema(connection)
    with atomic_write(connection):
        bay = read_bay(connection)
        cursor = connection.execute(
            'INSERT INTO listen_orders(issue_id, program) VALUES (?, ?)',
            (bay['issue_id'], bay['program']))
        return cursor.lastrowid


def return_listen_order(connection, order_id):
    """交还听单；若不再有占用补片位的旧单，回收补片槽。"""
    ensure_station_schema(connection)
    with atomic_write(connection):
        order = _order_row(connection, order_id)
        if order['status'] == 'active':
            connection.execute(
                "UPDATE listen_orders SET status = 'returned', returned_at = datetime('now') "
                'WHERE id = ?', (order_id,))
        bay = read_bay(connection)
        pending = connection.execute(
            "SELECT 1 FROM patch_rounds WHERE status = 'loaded' LIMIT 1").fetchone()
        if pending is None:
            occupying = connection.execute(
                "SELECT COUNT(*) AS c FROM listen_orders WHERE status = 'active' AND issue_id <> ?",
                (bay['issue_id'],)).fetchone()['c']
            if occupying == 0:
                # 补片槽里是上一轮旧版的反向样值；已无旧单需要重建，即刻回收。
                connection.execute('UPDATE audio_bay SET spare_pcm = X\'\' WHERE singleton = 1')
        return order


def order_wav_bytes(connection, order):
    """按听单领出时绑定的交片原号重建整段 WAV。"""
    bay = read_bay(connection)
    if order['status'] == 'returned':
        raise StationError(404, f'听单 #{order["id"]} 已交还，固定取音地址已停止供音')
    if order['issue_id'] == bay['issue_id']:
        pcm = bytes(bay['full_pcm'])
    else:
        round_row = connection.execute(
            "SELECT * FROM patch_rounds WHERE old_issue = ? AND status = 'switched' "
            'ORDER BY id DESC LIMIT 1', (order['issue_id'],)).fetchone()
        if round_row is None:
            raise StationError(404, f'听单 #{order["id"]} 所领交片 #{order["issue_id"]} 的换版依据不在本机')
        positions = json.loads(round_row['positions'])
        inverse = bytes(bay['spare_pcm'])
        if len(inverse) != len(positions):
            raise StationError(409, '补片位样值与旧听单所需换版位置不一致')
        rebuilt = bytearray(bay['full_pcm'])
        for position, old_byte in zip(positions, inverse):
            rebuilt[position] = old_byte
        pcm = bytes(rebuilt)
    return encode_pcm_wav(value - 128 for value in pcm)


# ---------------------------------------------------------------------------
# 网页
# ---------------------------------------------------------------------------

STATION_STYLE = '''
:root { color-scheme: light; font-family: system-ui, sans-serif; background: #f4f1e8; color: #23261f; }
body { margin: 0; } main { max-width: 56rem; margin: auto; padding: 1.2rem 1.1rem 3rem; }
h1 { font-size: clamp(1.5rem, 4vw, 2.2rem); margin-bottom: .2rem; }
h2 { font-size: 1.15rem; margin-top: 1.4rem; }
section, article { margin: 1rem 0; padding: .9rem 1rem; background: #fffef8; border: 1px solid #dcd6c4; border-radius: .55rem; }
label { display: block; margin: .55rem 0; } input, button { font: inherit; }
input[type=file] { max-width: 100%; } button { padding: .42rem .85rem; cursor: pointer; border-radius: .35rem; border: 1px solid #2c5b49; background: #2c5b49; color: #fff; }
button.secondary { background: #fff; color: #2c5b49; }
a { color: #245746; } code { background: #efeade; padding: .08rem .3rem; border-radius: .25rem; word-break: break-all; }
audio { display: block; max-width: 100%; margin: .6rem 0; }
.hint, .sub { color: #5c5a4e; font-size: .92rem; }
.badge { display: inline-block; padding: .05rem .5rem; border-radius: 999px; font-size: .85rem; margin-left: .35rem; }
.slot-badge { background: #f6e2c4; color: #7a4a12; border: 1px solid #e0b878; }
.current-badge { background: #dcebe2; color: #1f5138; border: 1px solid #9cc7ae; }
.returned-badge { background: #e6e4dc; color: #55534a; border: 1px solid #c9c6b8; }
.stopped { color: #8b291a; }
.order + .order { margin-top: .8rem; }
.url { font-size: .92rem; }
'''


def station_page(title, content, status=200):
    html = f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{text(title)} · 配音接班机</title>
<style>{STATION_STYLE}</style></head>
<body><main>
<h1>槐声 · 配音接班机</h1>
<p class="sub">独立接班库（与馆台分库）· 馆台停机仍可载入、切版、领听和交还</p>
<h2>{text(title)}</h2>
{content}
</main></body></html>'''
    return Response(status, html.encode('utf-8'))


def _badge(order, current_issue):
    if order['status'] == 'returned':
        return '<span class="badge returned-badge">已交还 · 停止供音</span>'
    if order['issue_id'] == current_issue:
        return f'<span class="badge current-badge">在用版 #{order["issue_id"]}</span>'
    return f'<span class="badge slot-badge">旧版 #{order["issue_id"]} 仍占补片位</span>'


def render_dashboard(connection):
    ensure_station_schema(connection)
    bay = read_bay(connection)
    slot = measure(connection)
    pending = connection.execute(
        "SELECT * FROM patch_rounds WHERE status = 'loaded' ORDER BY id DESC LIMIT 1").fetchone()
    rounds = connection.execute('SELECT * FROM patch_rounds ORDER BY id').fetchall()
    orders = connection.execute('SELECT * FROM listen_orders ORDER BY id').fetchall()

    status_card = f'''<section><h2>在用版本与槽位</h2>
<p>节目 <strong>{text(bay['program'])}</strong> · 在用交片原号 <strong>#{bay['issue_id']}</strong></p>
<p>整片槽：{slot['full_samples']}/{slot['sample_count']} 样值（恰为一片）·
补片槽：{slot['spare_samples']}/{slot['capacity']} 样值（至多 K={slot['capacity']}）</p>
<p><a href="/audio">普通整取当前整片 WAV（/audio）</a></p></section>'''

    if pending is not None:
        pending_card = f'''<section><h2>补片已载入，备妥待切</h2>
<p>第 {pending['round_no']} 轮补片：交片 #{pending['old_issue']} → #{pending['new_issue']}
（节目 {text(pending['program'])} · {pending['sample_count']} 样值 ·
{len(json.loads(pending['positions']))} 个变更样值）</p>
<p class="hint">切版无需等待旧单归还；确认后在用版立即变为 #{pending['new_issue']}，
此后新领听单直接听新版，已领旧单仍按各自原号兑现。</p>
<form action="/handoff/switch" method="post">
<input type="hidden" name="new" value="{pending['new_issue']}">
<button>确认切到交片 #{pending['new_issue']}</button></form></section>'''
    else:
        pending_card = ''

    load_card = '''<section><h2>载入馆台补片</h2>
<form action="/handoff/patch" method="post" enctype="multipart/form-data">
<label>补片文件（馆台交片页 <code>/issue/patch?old=旧号&amp;new=新号</code> 下载）
<input type="file" name="patch" accept=".hspatch,.json,application/octet-stream" required></label>
<button>载入补片</button></form>
<p class="hint">每轮只办一份补片。仍有上轮旧单未还齐、底版原号或声音不符、
补片损坏或变更样值超过 K 时，载入返回 409，在用版和已领听单保持原样；
格式坏的来件返回 400。最后一张旧单交还后即可载入下一份合格补片。</p></section>'''

    listen_card = f'''<section><h2>领听</h2>
<form action="/handoff/listen" method="post">
<button>领取当前在用版（交片 #{bay['issue_id']}）听单</button></form>
<p class="hint">每张听单的 WAV 地址固定为 <code>/listen/&#123;id&#125;/audio</code>，
整取与任意单段 Range 都对应领出时的交片；服务重开后仍可照听，交还即停止取音。</p></section>'''

    if orders:
        order_items = []
        for order in orders:
            audio_url = f'/listen/{order["id"]}/audio'
            badge = _badge(order, bay['issue_id'])
            if order['status'] == 'active':
                player = audio_player(audio_url, f'听单 #{order["id"]} · 交片 #{order["issue_id"]}')
                action = (f'<form action="/listen/{order["id"]}/return" method="post">'
                          '<button class="secondary">交还听单</button></form>')
            else:
                player = ''
                action = '<p class="stopped">已交还，原址停止供音。</p>'
            order_items.append(f'''<article class="order">
<p><a href="/listen/{order['id']}"><strong>听单 #{order['id']}</strong></a> ·
领到交片原号 <strong>#{order['issue_id']}</strong>（节目 {text(order['program'])}）{badge}</p>
<p class="url">固定取音地址 <code>{audio_url}</code></p>
{player}{action}</article>''')
        orders_card = '<section><h2>听单（含仍占补片位的旧单）</h2>' + ''.join(order_items) + '</section>'
    else:
        orders_card = '<section><h2>听单</h2><p>尚无听单，可先领取当前在用版听单。</p></section>'

    if rounds:
        round_items = []
        for round_row in rounds:
            label = '已载入待切' if round_row['status'] == 'loaded' else '已切版'
            round_items.append(
                f'<li>第 {round_row["round_no"]} 轮：交片 #{round_row["old_issue"]} → '
                f'#{round_row["new_issue"]} · {len(json.loads(round_row["positions"]))} 个变更样值 · {label}</li>')
        rounds_card = '<section><h2>补片轮次与校验依据</h2><ul>' + ''.join(round_items) + '</ul></section>'
    else:
        rounds_card = ''

    return station_page('接班首页', status_card + pending_card + load_card + listen_card
                        + orders_card + rounds_card)


def render_order_page(connection, order_id):
    ensure_station_schema(connection)
    order = _order_row(connection, order_id)
    if order['status'] == 'active':
        player = audio_player(f'/listen/{order_id}/audio',
                              f'听单 #{order_id} · 交片 #{order["issue_id"]}')
        body = f'''<section><p>本单领到的交片原号：<strong>#{order['issue_id']}</strong>
（节目 {text(order['program'])}）</p>
<p>状态：领取中 · 固定取音地址 <code>/listen/{order_id}/audio</code></p>
{player}
<form action="/listen/{order_id}/return" method="post">
<button>交还听单</button></form></section>
<p><a href="/">返回接班页</a></p>'''
    else:
        returned_at = text(order['returned_at'] or '')
        body = f'''<section><p>听单 #{order_id} 领到的交片原号为 <strong>#{order['issue_id']}</strong>
（节目 {text(order['program'])}）。</p>
<p>状态：<strong>已交还</strong>{'（交还时间 ' + returned_at + '）' if returned_at else ''}。</p>
<p role="alert">固定取音地址 <code>/listen/{order_id}/audio</code> 已停止供音。</p></section>
<p><a href="/">返回接班页</a></p>'''
    return station_page(f'听单 #{order_id}', body)


def read_station_page(connection, path, query=None):
    if path == '/health':
        return Response(200, b'ok\n', 'text/plain; charset=utf-8')
    if path == '/':
        return render_dashboard(connection)
    if path == '/audio':
        row = read_bay(connection)
        return wav_response(encode_pcm_wav(value - 128 for value in row['full_pcm']))
    match = ORDER_PATH.fullmatch(path)
    if match is not None:
        number = int(match.group(1))
        if match.group(2):
            order = _order_row(connection, number)
            return wav_response(order_wav_bytes(connection, order))
        return render_order_page(connection, number)
    return error_page(404, '没有这个接班页')


def read_page(connection, path):
    """旧脚手架入口的兼容包装：只处理 GET 页面与音频路径。"""
    return read_station_page(connection, path, {})


# ---------------------------------------------------------------------------
# HTTP 处理
# ---------------------------------------------------------------------------

def parse_patch_upload(content_type, body):
    media_type = content_type.split(';', 1)[0].strip().lower()
    if media_type != 'multipart/form-data':
        raise InvalidForm('请使用 multipart/form-data 表单，并以字段 patch 上传补片文件')
    if '\r' in content_type or '\n' in content_type:
        raise InvalidForm('无法读取上传格式')
    message = BytesParser(policy=policy.default).parsebytes(
        b'Content-Type: ' + content_type.encode('ascii') +
        b'\r\nMIME-Version: 1.0\r\n\r\n' + body)
    if not message.is_multipart() or message.defects:
        raise InvalidForm('上传内容不完整')
    contents = []
    for part in message.iter_parts():
        name = part.get_param('name', header='content-disposition')
        if name != 'patch':
            continue
        if part.is_multipart() or part.defects:
            raise InvalidForm('补片字段无效')
        content = part.get_payload(decode=True)
        if content is None or part.defects:
            raise InvalidForm('补片文件内容不完整')
        contents.append(content)
    if len(contents) != 1:
        raise InvalidForm('表单必须包含且只能包含一个名为 patch 的补片文件')
    return contents[0]


def handle_station_post(connection, path, content_type, body):
    if path == '/handoff/patch':
        raw = parse_patch_upload(content_type, body)
        load_patch_upload(connection, raw)
        return redirect('/')
    if path == '/handoff/switch':
        fields = _form(content_type, body)
        new_number = form_number(fields, 'new')
        switch_patch(connection, new_number)
        return redirect('/')
    if path == '/handoff/listen':
        order_id = create_listen_order(connection)
        return redirect(f'/listen/{order_id}')
    return_match = LISTEN_RETURN_PATH.fullmatch(path)
    if return_match is not None:
        order_id = int(return_match.group(1))
        return_listen_order(connection, order_id)
        return redirect(f'/listen/{order_id}')
    return error_page(404, '没有这个办理入口')


class StationHandler(_Handler):
    def _read_request_body(self):
        length = self.headers.get('Content-Length', '')
        if not re.fullmatch(r'[0-9]{1,10}', length):
            raise StationError(400, '请求长度无效')
        size = int(length)
        if size > MAX_REQUEST_BYTES:
            raise StationError(413, '请求内容超过 8 MiB 上限')
        body = self.rfile.read(size)
        if len(body) != size:
            raise StationError(400, '请求内容不完整')
        return body

    def _dispatch(self, *, writing=False):
        try:
            target = urlsplit(self.path)
        except ValueError:
            self._send(error_page(400, '请求地址无效'))
            return
        try:
            with closing(connect_database(self.server.database)) as connection:
                ensure_station_schema(connection)
                if writing:
                    body = self._read_request_body()
                    response = handle_station_post(
                        connection, target.path, self.headers.get('Content-Type', ''), body)
                else:
                    query = parse_qs(target.query, keep_blank_values=True)
                    response = read_station_page(connection, target.path, query)
        except StationError as exc:
            response = error_page(exc.status, exc.message)
        except PatchFormatError as exc:
            response = error_page(400, str(exc))
        except PatchVerificationError as exc:
            response = error_page(409, str(exc))
        except InvalidForm as exc:
            response = error_page(400, str(exc))
        except sqlite3.Error as exc:
            response = error_page(500, f'接班库处理失败：{exc}')
        except Exception as exc:  # 任何意外都给出 HTTP 响应，避免连接被直接断开
            response = error_page(500, f'接班机处理失败：{type(exc).__name__}: {exc}')
        requested_range = self.headers.get('Range')
        if not writing and response.content_type == 'audio/wav' and requested_range:
            response = _audio_range(response, requested_range)
        self._send(response)


def create_station(database, port=0):
    if not Path(database).is_file():
        raise ValueError('先领入整片')
    with closing(connect_database(database)) as connection:
        read_bay(connection)
        ensure_station_schema(connection)
    server = ThreadingHTTPServer(('127.0.0.1', port), StationHandler)
    server.database = database
    return server


def fixture_issues(desk):
    if desk.takes.list_programs():
        raise ValueError('样例须用新的馆台库')
    first = desk.archive.get(seed_workbench(desk, 'short'))
    results = [first]
    seen = first.manifest.revision_id
    for label, samples in (('乙', [100, 90]), ('丙', [100, 50]),
                           ('丁', [99, 50]), ('戊', [100, 70])):
        take = register_take(desk.takes, 'P', label, encode_pcm_wav(samples))
        layout = TrackLayout(TrackPlacement(take.take_id, 0), None, False)
        revision = save_draft(desk.revisions, desk.takes, DraftCommand('P', seen, layout))
        proof = freeze_proof(desk.proofs, desk.revisions, desk.takes, revision.id)
        approval = record_decision(desk.decisions, desk.proofs, proof.id, 'approve', '样例校样')
        results.append(issue_mix(desk.archive, desk.proofs, desk.decisions, proof.id, approval.id))
        seen = revision.id
    return results


def make_sample(directory):
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    source_db, station_db = directory / 'source.sqlite3', directory / 'station.sqlite3'
    if source_db.exists() or station_db.exists():
        raise ValueError('样例目录已有馆台或接班库')
    with open_workbench(source_db) as desk:
        issues = fixture_issues(desk)
    first = issues[0]
    with closing(connect_database(station_db)) as connection:
        install(connection, first.manifest.program, first.id, first.wav, 1)
    return station_db, issues


def check_initial_station():
    with TemporaryDirectory() as directory:
        database, issues = make_sample(directory)
        expected = [(100, 70), (100, 90), (100, 50), (99, 50), (100, 70)]
        if [decode_pcm_wav(issue.wav) for issue in issues] != expected:
            raise RuntimeError('馆台样例交片声音不符')
        with closing(connect_database(database)) as connection:
            if measure(connection) != {'full_samples': 2, 'spare_samples': 0,
                                       'sample_count': 2, 'capacity': 1}:
                raise RuntimeError('初装容量不符')
            try:
                connection.execute('UPDATE audio_bay SET spare_pcm = ?', (b'01',))
            except sqlite3.IntegrityError:
                pass
            else:
                raise RuntimeError('槽位没有拒绝超容量写入')
        for _ in range(2):
            with create_station(database) as server:
                thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
                thread.start()
                try:
                    with closing(HTTPConnection('127.0.0.1', server.server_port, timeout=5)) as client:
                        client.request('GET', '/audio')
                        response = client.getresponse()
                        if response.status != 200 or response.read() != issues[0].wav:
                            raise RuntimeError('接班机整片声音不符')
                        client.request('GET', '/audio', headers={'Range': 'bytes=45-45'})
                        response = client.getresponse()
                        if response.status != 206 or response.getheader('Content-Range') != 'bytes 45-45/46' or response.read() != b'\xc6':
                            raise RuntimeError('接班机末样值不符')
                finally:
                    server.shutdown()
                    thread.join()
    print('初装交片 #1 已重开读回，末样值 70。')


def main():
    parser = argparse.ArgumentParser(description='独立的配音接班机')
    commands = parser.add_subparsers(dest='command', required=True)
    init = commands.add_parser('init')
    init.add_argument('--db', required=True)
    init.add_argument('--program', required=True)
    init.add_argument('--issue', type=int, required=True)
    init.add_argument('--wav', type=Path, required=True)
    init.add_argument('--capacity', type=int, required=True)
    serve = commands.add_parser('serve')
    serve.add_argument('--db', required=True)
    serve.add_argument('--port', type=int, default=8766)
    commands.add_parser('inspect').add_argument('--db', required=True)
    commands.add_parser('sample').add_argument('--directory', required=True, type=Path)
    commands.add_parser('check')
    args = parser.parse_args()
    try:
        if args.command == 'init':
            wav = args.wav.read_bytes()
            with closing(connect_database(args.db)) as connection:
                install(connection, args.program, args.issue, wav, args.capacity)
        elif args.command == 'serve':
            with create_station(args.db, args.port) as server:
                print(f'http://127.0.0.1:{server.server_port}/', flush=True)
                try:
                    server.serve_forever()
                except KeyboardInterrupt:
                    pass
        elif args.command == 'inspect':
            with closing(connect_database(args.db)) as connection:
                print(json.dumps(measure(connection), sort_keys=True))
        elif args.command == 'sample':
            station, issues = make_sample(args.directory)
            print(json.dumps({'issues': [issue.id for issue in issues], 'station': str(station)},
                             ensure_ascii=False))
        else:
            check_initial_station()
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f'{exc}\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

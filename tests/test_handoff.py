"""接班机补片换版全流程回归（对应 HANDOFF.md 的样例办理链）。"""

from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import unittest

from arrangement.drafts import DraftCommand, save_draft
from arrangement.tracks import TrackLayout, TrackPlacement
from delivery.issue import issue_mix
from delivery.server import create_server as create_delivery_server, open_workbench
from handoff_patch import parse_patch_file
from handoff_station import create_station, make_sample, measure
from recordings.intake import register_take
from recordings.pcm import encode_pcm_wav
from rendering.proofs import freeze_proof
from review.decisions import record_decision
from tests.support import Browser, location_id
from workbench_db import connect_database


def serve_in_thread(server):
    thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
    thread.start()
    return thread


def upload_patch(browser, patch_bytes, *, field='patch', boundary='handoff-test-boundary',
                 filename='handoff-patch.hspatch', content_type='application/octet-stream'):
    head = (f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; '
            f'filename="{filename}"\r\nContent-Type: {content_type}\r\n\r\n').encode('ascii')
    body = head + patch_bytes + f'\r\n--{boundary}--\r\n'.encode('ascii')
    return browser.request('POST', '/handoff/patch', body,
                          {'Content-Type': f'multipart/form-data; boundary={boundary}'})


def range_byte(browser, path, spec='bytes=45-45'):
    reply = browser.request('GET', path, headers={'Range': spec})
    return reply


class HandoffScenarioTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.sample_dir = self.root / 'sample'
        self.station_db, self.issues = make_sample(self.sample_dir)
        self.source_db = self.sample_dir / 'source.sqlite3'
        self.delivery = create_delivery_server(str(self.source_db))
        self.station = create_station(str(self.station_db))
        self.delivery_thread = serve_in_thread(self.delivery)
        self.station_thread = serve_in_thread(self.station)
        self.hall = Browser(self.delivery.server_port)
        self.machine = Browser(self.station.server_port)

    def tearDown(self):
        self.delivery.shutdown()
        self.station.shutdown()
        self.delivery_thread.join()
        self.station_thread.join()
        self.delivery.server_close()
        self.station.server_close()
        self.temp.cleanup()

    def restart_machine(self):
        self.station.shutdown()
        self.station_thread.join()
        self.station.server_close()
        self.station = create_station(str(self.station_db))
        self.station_thread = serve_in_thread(self.station)
        self.machine = Browser(self.station.server_port)

    def slot_measure(self):
        with closing(connect_database(str(self.station_db))) as connection:
            return measure(connection)

    def patch(self, old, new):
        reply = self.hall.get(f'/issue/patch?old={old}&new={new}')
        self.assertEqual(reply.status, 200, reply.body[:300])
        return reply.body

    def test_delivery_patch_endpoint_contract(self):
        page = self.hall.get('/issue')
        self.assertEqual(page.status, 200)
        self.assertIn('action="/issue/patch"', page.text)
        self.assertIn('name="old"', page.text)
        self.assertIn('name="new"', page.text)
        self.assertIn('交片 #1</a> · 节目 P · 2 样值', page.text)

        patch = self.patch(1, 2)
        parsed = parse_patch_file(patch)
        self.assertEqual((parsed.program, parsed.old_issue, parsed.new_issue, parsed.sample_count),
                         ('P', 1, 2, 2))
        self.assertEqual((parsed.positions, parsed.new_pcm), ((1,), (218,)))

        self.assertEqual(self.hall.get('/issue/patch?old=1&new=1').status, 409)
        # 等长不同号即可制作（#1→#4 有两个变更样值，容量问题发生在接班机侧）。
        self.assertEqual(self.hall.get('/issue/patch?old=1&new=4').status, 200)
        self.assertEqual(self.hall.get('/issue/patch?old=99&new=2').status, 404)
        self.assertEqual(self.hall.get('/issue/patch?old=abc&new=2').status, 400)
        self.assertEqual(self.hall.get('/issue/patch?new=2').status, 400)
        self.assertEqual(self.hall.get('/issue/patch?old=1').status, 400)
        duplicate = self.hall.get('/issue/patch?old=1&new=2&old=3')
        self.assertEqual(duplicate.status, 400)
        # 原交片领取照常。
        original = self.hall.get('/issues/1/audio')
        self.assertEqual(original.status, 200)
        self.assertEqual(original.body, self.issues[0].wav)

    def test_patch_requires_same_program_and_equal_length(self):
        with open_workbench(str(self.source_db)) as desk:
            q_take = register_take(desk.takes, 'Q', 'Q对白', encode_pcm_wav([100, 70]))
            q_layout = TrackLayout(TrackPlacement(q_take.take_id, 0), None, False)
            q_revision = save_draft(desk.revisions, desk.takes, DraftCommand('Q', None, q_layout))
            q_proof = freeze_proof(desk.proofs, desk.revisions, desk.takes, q_revision.id)
            q_approval = record_decision(desk.decisions, desk.proofs, q_proof.id, 'approve', 'Q核准')
            q_issue = issue_mix(desk.archive, desk.proofs, desk.decisions, q_proof.id, q_approval.id)

            head = desk.revisions.get_head('P').id
            p3_take = register_take(desk.takes, 'P', '三样值对白', encode_pcm_wav([100, 80, 60]))
            p3_layout = TrackLayout(TrackPlacement(p3_take.take_id, 0), None, False)
            p3_revision = save_draft(desk.revisions, desk.takes, DraftCommand('P', head, p3_layout))
            p3_proof = freeze_proof(desk.proofs, desk.revisions, desk.takes, p3_revision.id)
            p3_approval = record_decision(desk.decisions, desk.proofs, p3_proof.id, 'approve', '三值核准')
            p3_issue = issue_mix(desk.archive, desk.proofs, desk.decisions, p3_proof.id, p3_approval.id)

        cross = self.hall.get(f'/issue/patch?old=1&new={q_issue.id}')
        self.assertEqual(cross.status, 409)
        self.assertIn('跨节目', cross.text)
        length = self.hall.get(f'/issue/patch?old=1&new={p3_issue.id}')
        self.assertEqual(length.status, 409)
        self.assertIn('等长', length.text)
        reverse = self.hall.get(f'/issue/patch?old={p3_issue.id}&new=1')
        self.assertEqual(reverse.status, 409)
        self.assertIn('等长', reverse.text)

    def test_full_walkthrough_switch_orders_ranges_restart_and_returns(self):
        patch_12 = self.patch(1, 2)
        patch_23 = self.patch(2, 3)
        self.assertEqual(parse_patch_file(patch_23).new_pcm, (178,))

        # 先领出两张甲（#1）听单。
        order_a1 = location_id(self.machine.post('/handoff/listen'))
        order_a2 = location_id(self.machine.post('/handoff/listen'))
        a1_page = self.machine.get(f'/listen/{order_a1}')
        self.assertEqual(a1_page.status, 200)
        self.assertIn('交片原号：<strong>#1</strong>', a1_page.text)
        self.assertIn(f'src="/listen/{order_a1}/audio"', a1_page.text)

        # 载入甲→乙；备妥期间槽位存 1 个新样值。
        loaded = upload_patch(self.machine, patch_12)
        self.assertEqual(loaded.status, 303, loaded.text[:800])
        self.assertEqual(loaded.location(), '/')
        self.assertEqual(self.slot_measure(),
                         {'full_samples': 2, 'spare_samples': 1, 'sample_count': 2, 'capacity': 1})
        dashboard = self.machine.get('/')
        self.assertIn('交片 #1 → #2', dashboard.text)
        self.assertIn('name="new" value="2"', dashboard.text)
        self.assertIn('在用交片原号 <strong>#1</strong>', dashboard.text)

        # 切版后新领乙单立即听新版。
        switched = self.machine.post('/handoff/switch', new=2)
        self.assertEqual(switched.status, 303)
        self.assertEqual(switched.location(), '/')
        self.assertEqual(self.slot_measure()['full_samples'], 2)
        self.assertLessEqual(self.slot_measure()['spare_samples'], 1)
        dashboard = self.machine.get('/')
        self.assertIn('在用交片原号 <strong>#2</strong>', dashboard.text)
        self.assertIn('旧版 #1 仍占补片位', dashboard.text)

        order_b = location_id(self.machine.post('/handoff/listen'))
        self.assertIn('交片原号：<strong>#2</strong>',
                      self.machine.get(f'/listen/{order_b}').text)

        # 甲、乙固定地址的末样值分别为 198、218；整取与签存 WAV 一致。
        a1_last = range_byte(self.machine, f'/listen/{order_a1}/audio')
        self.assertEqual(a1_last.status, 206)
        self.assertEqual(a1_last.headers['content-range'], 'bytes 45-45/46')
        self.assertEqual(a1_last.body, b'\xc6')
        b_last = range_byte(self.machine, f'/listen/{order_b}/audio')
        self.assertEqual(b_last.status, 206)
        self.assertEqual(b_last.body, b'\xda')
        self.assertEqual(self.machine.get(f'/listen/{order_a1}/audio').body, self.issues[0].wav)
        self.assertEqual(self.machine.get(f'/listen/{order_b}/audio').body, self.issues[1].wav)
        over = self.machine.request('GET', f'/listen/{order_b}/audio', headers={'Range': 'bytes=100-200'})
        self.assertEqual(over.status, 416)
        self.assertEqual(over.headers['content-range'], 'bytes */46')

        # 原库重开后两个固定地址仍兑现各自声音。
        self.restart_machine()
        self.assertEqual(range_byte(self.machine, f'/listen/{order_a1}/audio').body, b'\xc6')
        self.assertEqual(range_byte(self.machine, f'/listen/{order_b}/audio').body, b'\xda')
        self.assertEqual(self.machine.get(f'/listen/{order_a1}/audio').body, self.issues[0].wav)
        self.assertEqual(self.machine.get(f'/listen/{order_b}/audio').body, self.issues[1].wav)
        self.assertIn('旧版 #1 仍占补片位', self.machine.get('/').text)

        # 只交还一张甲单：乙→丙仍因上轮旧单未齐被拒。
        returned = self.machine.post(f'/listen/{order_a1}/return')
        self.assertEqual(returned.status, 303)
        self.assertEqual(returned.location(), f'/listen/{order_a1}')
        self.assertEqual(self.machine.get(f'/listen/{order_a1}/audio').status, 404)
        self.assertIn('已交还', self.machine.get(f'/listen/{order_a1}').text)
        self.assertEqual(self.slot_measure()['spare_samples'], 1)  # 另一张甲单仍在

        blocked = upload_patch(self.machine, patch_23)
        self.assertEqual(blocked.status, 409)
        self.assertIn('上轮旧单', blocked.text)
        dashboard = self.machine.get('/')
        self.assertIn('在用交片原号 <strong>#2</strong>', dashboard.text)
        self.assertNotIn('备妥待切', dashboard.text)

        # 交还最后一张甲单：原址停音，补片槽回收，可载入乙→丙。
        self.machine.post(f'/listen/{order_a2}/return')
        self.assertEqual(self.machine.get(f'/listen/{order_a2}/audio').status, 404)
        self.assertEqual(self.slot_measure()['spare_samples'], 0)

        loaded_23 = upload_patch(self.machine, patch_23)
        self.assertEqual(loaded_23.status, 303, loaded_23.text[:800])
        self.assertEqual(self.slot_measure()['spare_samples'], 1)
        switch_23 = self.machine.post('/handoff/switch', new=3)
        self.assertEqual(switch_23.status, 303)
        self.assertEqual(self.slot_measure()['full_samples'], 2)
        self.assertLessEqual(self.slot_measure()['spare_samples'], 1)

        # 乙单读到的仍是 218；新领丙单读到 178。
        self.assertEqual(range_byte(self.machine, f'/listen/{order_b}/audio').body, b'\xda')
        self.assertEqual(self.machine.get(f'/listen/{order_b}/audio').body, self.issues[1].wav)
        order_c = location_id(self.machine.post('/handoff/listen'))
        c_last = range_byte(self.machine, f'/listen/{order_c}/audio')
        self.assertEqual(c_last.body, b'\xb2')
        self.assertEqual(self.machine.get(f'/listen/{order_c}/audio').body, self.issues[2].wav)
        dashboard = self.machine.get('/')
        self.assertIn('在用交片原号 <strong>#3</strong>', dashboard.text)
        self.assertIn('旧版 #2 仍占补片位', dashboard.text)
        self.assertIn(f'听单 #{order_c}', dashboard.text)

        # 再次重开，乙、丙地址照旧。
        self.restart_machine()
        self.assertEqual(range_byte(self.machine, f'/listen/{order_b}/audio').body, b'\xda')
        self.assertEqual(range_byte(self.machine, f'/listen/{order_c}/audio').body, b'\xb2')

    def test_bad_patches_rejected_and_current_state_preserved(self):
        order_a = location_id(self.machine.post('/handoff/listen'))
        self.assertEqual(range_byte(self.machine, f'/listen/{order_a}/audio').body, b'\xc6')

        patch_52 = self.patch(5, 2)   # 戊(#5，与甲同声但原号不同) → 乙：底版原号不符
        reply = upload_patch(self.machine, patch_52)
        self.assertEqual(reply.status, 409)
        self.assertIn('底版不符', reply.text)

        patch_14 = self.patch(1, 4)   # 甲→丁有两个变更样值，K=1：超容量
        reply = upload_patch(self.machine, patch_14)
        self.assertEqual(reply.status, 409)
        self.assertIn('超容量', reply.text)

        patch_12 = self.patch(1, 2)
        tampered = patch_12.replace(b'\n    218\n', b'\n    219\n', 1)
        self.assertNotEqual(tampered, patch_12)
        reply = upload_patch(self.machine, tampered)  # 改动变更声音：完整性失败
        self.assertEqual(reply.status, 409)
        self.assertIn('校验', reply.text)

        truncated = patch_12[: len(patch_12) // 2]
        self.assertEqual(upload_patch(self.machine, truncated).status, 409)
        garbage = upload_patch(self.machine, b'just some random bytes without magic')
        self.assertEqual(garbage.status, 400)

        # 在用甲与已领甲单原样播放，槽位未被污染。
        dashboard = self.machine.get('/')
        self.assertIn('在用交片原号 <strong>#1</strong>', dashboard.text)
        self.assertNotIn('备妥待切', dashboard.text)
        self.assertEqual(range_byte(self.machine, f'/listen/{order_a}/audio').body, b'\xc6')
        self.assertEqual(self.machine.get(f'/listen/{order_a}/audio').body, self.issues[0].wav)
        self.assertEqual(self.slot_measure(),
                         {'full_samples': 2, 'spare_samples': 0, 'sample_count': 2, 'capacity': 1})

        # 合格的甲→乙仍可载入并切版。
        self.assertEqual(upload_patch(self.machine, patch_12).status, 303)
        self.assertEqual(self.machine.post('/handoff/switch', new=2).status, 303)
        new_order = location_id(self.machine.post('/handoff/listen'))
        self.assertEqual(range_byte(self.machine, f'/listen/{new_order}/audio').body, b'\xda')

    def test_malformed_forms_and_unknown_numbers(self):
        # 非 multipart 上传。
        reply = self.machine.request(
            'POST', '/handoff/patch', b'{}', {'Content-Type': 'application/json'})
        self.assertEqual(reply.status, 400)
        # multipart 体损坏。
        reply = self.machine.request(
            'POST', '/handoff/patch', b'--b\r\nnot a valid multipart',
            {'Content-Type': 'multipart/form-data; boundary=b'})
        self.assertEqual(reply.status, 400)
        # 缺少 patch 字段。
        boundary = 'only-fields'
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="other"\r\n\r\nx\r\n'
                f'--{boundary}--\r\n').encode()
        reply = self.machine.request('POST', '/handoff/patch', body,
                                     {'Content-Type': f'multipart/form-data; boundary={boundary}'})
        self.assertEqual(reply.status, 400)
        # 切版表单号码格式错 / 没有待切补片。
        self.assertEqual(self.machine.post('/handoff/switch', new='abc').status, 400)
        self.assertEqual(self.machine.post('/handoff/switch', new=2).status, 409)
        # 未知听单。
        self.assertEqual(self.machine.get('/listen/999').status, 404)
        self.assertEqual(self.machine.get('/listen/999/audio').status, 404)
        self.assertEqual(self.machine.post('/listen/999/return').status, 404)
        # 未知页面与未知办理入口。
        self.assertEqual(self.machine.get('/nope').status, 404)
        self.assertEqual(self.machine.post('/nope').status, 404)

    def test_pending_patch_blocks_second_load_and_switch_must_match(self):
        patch_12 = self.patch(1, 2)
        self.assertEqual(upload_patch(self.machine, patch_12).status, 303)
        again = upload_patch(self.machine, patch_12)
        self.assertEqual(again.status, 409)
        self.assertIn('每轮只办一份补片', again.text)
        # 切版号与待切目标不符。
        bad_switch = self.machine.post('/handoff/switch', new=3)
        self.assertEqual(bad_switch.status, 409)
        # 状态仍是 #1，且备妥期间新领单听甲。
        pending_order = location_id(self.machine.post('/handoff/listen'))
        self.assertEqual(range_byte(self.machine, f'/listen/{pending_order}/audio').body, b'\xc6')
        # 正确切版后该单在切版前领取，仍绑定 #1，切版后按旧版兑现。
        self.assertEqual(self.machine.post('/handoff/switch', new=2).status, 303)
        self.assertEqual(range_byte(self.machine, f'/listen/{pending_order}/audio').body, b'\xc6')

    def test_zero_change_patch_between_equal_sound_issues(self):
        # 戊 #5 与甲 #1 声音相同但原号各自独立；用 #5 初装一台接班机。
        other_db = self.root / 'station5.sqlite3'
        with closing(connect_database(str(other_db))) as connection:
            from handoff_station import install
            install(connection, 'P', 5, self.issues[4].wav, 1)
        other = create_station(str(other_db))
        thread = serve_in_thread(other)
        try:
            browser = Browser(other.server_port)
            patch_51 = self.patch(5, 1)  # 零变更
            parsed = parse_patch_file(patch_51)
            self.assertEqual(parsed.positions, ())
            self.assertEqual(upload_patch(browser, patch_51).status, 303)
            with closing(connect_database(str(other_db))) as check_conn:
                self.assertEqual(
                    measure(check_conn),
                    {'full_samples': 2, 'spare_samples': 0, 'sample_count': 2, 'capacity': 1})
            self.assertEqual(browser.post('/handoff/switch', new=1).status, 303)
            order_id = location_id(browser.post('/handoff/listen'))
            audio = browser.get(f'/listen/{order_id}/audio')
            self.assertEqual(audio.status, 200)
            self.assertEqual(audio.body, self.issues[0].wav)
            self.assertEqual(audio.body, self.issues[4].wav)
        finally:
            other.shutdown()
            thread.join()
            other.server_close()


if __name__ == '__main__':
    unittest.main()

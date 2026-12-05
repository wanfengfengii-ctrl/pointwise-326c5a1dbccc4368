import json
import re

from delivery.server import open_workbench
from seed_demo import seed_workbench
from tests.support import WorkbenchTest, location_id, wav_samples


class DeliveryTests(WorkbenchTest):
    def test_v6_pending_and_returned_proof_cannot_issue(self):
        revision = self.draft(self.take([80], '原对白'))
        proof = self.proof(revision)
        self.assertEqual(self.browser.post('/issue', proof=proof, approval='').status, 409)
        self.assertEqual(self.browser.post(f'/reviews/{proof}', kind='return', note='').status, 422)
        self.decision(proof, 'return', '请降低伴声')
        result = self.browser.post('/issue', proof=proof, approval='')
        self.assertEqual(result.status, 409)
        self.assertEqual(self.issued_ids(), [])
        view = self.browser.get(f'/reviews/{proof}').text
        self.assertIn('已退改', view)
        self.assertIn('请降低伴声', view)
        self.assertIn(f'固定稿 #{proof}</a> · P · 已退改', self.browser.get('/reviews').text)
        new_revision = self.draft(self.take([60], '调整后的对白'), seen=revision)
        new_proof = self.proof(new_revision)
        approval = self.decision(new_proof)
        issued = location_id(self.browser.post('/issue', proof=new_proof, approval=approval))
        self.assertEqual(wav_samples(self.browser.get(f'/issues/{issued}/audio').body), [60])

    def test_v6_reject_id_is_not_an_approval(self):
        proof = self.proof(self.draft(self.take([80])))
        decision = self.decision(proof, 'return', '原录要再录')
        response = self.browser.post('/issue', proof=proof, approval=decision)
        self.assertEqual(response.status, 409)
        self.assertIn('退改稿不能签发', response.text)
        self.assertIn('原录要再录', self.browser.get(f'/reviews/{proof}').text)
        self.assertEqual(self.issued_ids(), [])

    def check_wrong_proof(self, *, same_audio):
        voice = self.take([80], '甲')
        first = self.draft(voice)
        proof_a = self.proof(first)
        approval = self.decision(proof_a)
        new_voice = self.take([80 if same_audio else 90], '乙')
        proof_b = self.proof(self.draft(new_voice, seen=first))
        self.assertNotEqual(proof_a, proof_b)
        self.assertEqual(self.mix_wav(proof_a) == self.mix_wav(proof_b), same_audio)
        result = self.browser.post('/issue', proof=proof_b, approval=approval)
        self.assertEqual(result.status, 409)
        self.assertIn('串稿', result.text)
        self.assertEqual(self.issued_ids(), [])
        self.assertIn('录段 #' + str(voice), self.browser.get(f'/proofs/{proof_a}').text)
        self.assertIn(f'核准 #{approval} · 所审固定稿 #{proof_a}', self.browser.get(f'/reviews/{proof_a}').text)
        original_issue = location_id(self.browser.post('/issue', proof=proof_a, approval=approval))
        self.assertEqual(self.issued_ids(), [original_issue])

    def test_v7_older_approval_rejected_for_new_proof(self):
        self.check_wrong_proof(same_audio=False)

    def test_v7_same_audio_wrong_proof(self):
        self.check_wrong_proof(same_audio=True)

    def test_v8_reopen_artifact_preserves_the_actual_wav_and_evidence(self):
        voice = self.take([80, 70], '签存对白')
        bed = self.take([40], '签存伴声')
        revision = self.draft(voice, bed=bed, voice_start=1, bed_start=1)
        proof = self.proof(revision)
        approval = self.decision(proof, note='实听后核准')
        issue = location_id(self.browser.post('/issue', proof=proof, approval=approval))
        url = f'/issues/{issue}'
        before = self.browser.get(url)
        initial_audio = self.browser.get(url + '/audio')
        self.assertEqual(before.status, 200)
        self.assertEqual(initial_audio.status, 200)
        self.assertEqual(initial_audio.body, self.mix_wav(proof))
        self.assertEqual(wav_samples(initial_audio.body), [0, 100, 70])
        new_voice = self.take([12], '新版对白')
        new_revision = self.draft(new_voice, seen=revision, voice_start=4)
        new_proof = self.proof(new_revision)
        self.assertEqual(wav_samples(self.mix_wav(new_proof)), [0, 0, 0, 0, 12])
        self.restart()
        self.assertIn(f'现稿修订 #{new_revision}', self.browser.get('/draft?program=P').text)
        after = self.browser.get(url)
        reread = self.browser.get(url + '/audio')
        self.assertEqual(after.status, 200)
        self.assertEqual(reread.status, 200)
        self.assertEqual(after.body, before.body)
        self.assertEqual(reread.body, initial_audio.body)
        self.assertIn(f'src="{url}/audio"', after.text)
        self.assertIn('实听后核准', after.text)
        self.assertIn('原声', after.text)
        self.assertIn('伴声', after.text)
        self.assertNotIn('新版对白', after.text)
        partial = self.browser.request('GET', url + '/audio', headers={'Range': 'bytes=1-5'})
        self.assertEqual(partial.status, 206)
        self.assertEqual(partial.headers['content-range'], f'bytes 1-5/{len(initial_audio.body)}')
        self.assertEqual(partial.body, initial_audio.body[1:6])
        refs = re.findall(r'href="/(?:revisions|proofs|reviews)/[0-9]+">(正式修订|固定稿|核准) #([0-9]+)', after.text)
        tracks = re.findall(r'href="/sources/([0-9]+)">录段 #[0-9]+</a> ([^<]+?) · 起点 ([0-9]+) · ([0-9]+) 样值 · (启用|关闭)', after.text)
        expected = {'references': [['正式修订', revision], ['固定稿', proof], ['核准', approval]],
                    'tracks': [[voice, '签存对白', 1, 2, '启用'], [bed, '签存伴声', 1, 1, '启用']],
                    'samples': [0, 100, 70]}
        actual = {'references': [[label, int(number)] for label, number in refs],
                  'tracks': [[int(number), source, int(start), int(length), state]
                             for number, source, start, length, state in tracks],
                  'samples': wav_samples(reread.body)}
        self.assertEqual(actual, expected)
        evidence = {'case_id': 'v8.reopen_artifact', 'input': {'voice': [80, 70], 'bed': [40],
                    'starts': [1, 1], 'later_voice': [12], 'later_start': 4},
                    'expected': [0, 100, 70], 'actual': wav_samples(initial_audio.body),
                    'downstream_expected': expected, 'downstream_actual': actual,
                    'code_paths': ['delivery/issue.py', 'delivery/manifest.py', 'delivery/archive.py',
                                   'delivery/playback.py', 'delivery/workbench.py'],
                    'oracle': '手算初版逐样混音，以下单时的 HTTP 返回编号和所提交的轨道事实独立核对重开档案。'}
        print('POINTWISE_SCENARIO ' + json.dumps(evidence, ensure_ascii=False, sort_keys=True))

    def test_v8_unknown_issue(self):
        self.assertEqual(self.browser.get('/issues/999').status, 404)
        self.assertEqual(self.browser.get('/issues/999/audio').status, 404)

    def counts(self, desk):
        tables = ('source_takes', 'draft_revisions', 'mix_proofs', 'review_decisions', 'issued_mixes')
        return {table: desk.connection.execute(f'SELECT count(*) FROM {table}').fetchone()[0]
                for table in tables}

    def test_v8_seed_repeat_retains_edit_and_original_issue(self):
        with open_workbench(self.database) as desk:
            seeded = seed_workbench(desk, 'short')
            initial_head = desk.revisions.get_head('P').id
            before = desk.archive.get(seeded)
        original_url = f'/issues/{seeded}'
        self.assertEqual(wav_samples(self.browser.get(original_url + '/audio').body), [100, 70])
        later = self.take([10], '用户后录')
        current = self.draft(later, seen=initial_head, voice_start=2)
        with open_workbench(self.database) as desk:
            counts = self.counts(desk)
            self.assertEqual(seed_workbench(desk, 'listenable'), seeded)
            self.assertEqual(self.counts(desk), counts)
            self.assertEqual(desk.archive.get(seeded), before)
        self.restart()
        self.assertEqual(self.issued_ids(), [seeded])
        self.assertIn(f'现稿修订 #{current}', self.browser.get('/draft?program=P').text)
        self.assertIn('用户后录', self.browser.get('/recordings?program=P').text)
        self.assertEqual(self.browser.get(original_url + '/audio').body, before.wav)

    def test_v8_seed_user_db_skips_insertion(self):
        voice = self.take([17, -21], '用户原录', '我的节目')
        revision = self.draft(voice, program='我的节目')
        proof = self.proof(revision)
        approval = self.decision(proof)
        issue = location_id(self.browser.post('/issue', proof=proof, approval=approval))
        with open_workbench(self.database) as desk:
            counts = self.counts(desk)
            snapshot = desk.archive.get(issue)
            self.assertIsNone(seed_workbench(desk, 'short'))
            self.assertEqual(self.counts(desk), counts)
            self.assertEqual(desk.takes.list_programs(), ['我的节目'])
            self.assertEqual(desk.revisions.get_head('我的节目').id, revision)
            self.assertEqual(desk.archive.get(issue), snapshot)
        self.restart()
        self.assertEqual(self.issued_ids(), [issue])
        self.assertEqual(wav_samples(self.browser.get(f'/issues/{issue}/audio').body), [17, -21])

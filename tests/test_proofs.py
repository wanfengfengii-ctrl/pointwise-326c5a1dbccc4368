import json
import re

from tests.support import WorkbenchTest, location_id, wav_samples


class ProofTests(WorkbenchTest):
    def mixed_case(self, voice_samples, bed_samples, voice_start=0, bed_start=0):
        voice = self.take(voice_samples, '对白')
        bed = self.take(bed_samples, '伴奏')
        return self.proof(self.draft(voice, bed=bed, voice_start=voice_start, bed_start=bed_start))

    def clipping(self, path):
        result = self.browser.get(path)
        self.assertEqual(result.status, 200)
        matched = re.search(r'id="clipped-positions">([^<]+)</span>', result.text)
        self.assertIsNotNone(matched)
        value = matched.group(1)
        return [] if value == '无' else [int(number) for number in value.split(', ')]

    def test_v3_clip_and_zero_for_track_end(self):
        proof = self.mixed_case([80, 70], [40])
        expected = {'samples': [100, 70], 'clipped': [0]}
        actual = {'samples': wav_samples(self.mix_wav(proof)), 'clipped': self.clipping(f'/proofs/{proof}')}
        self.assertEqual(actual, expected)
        review = self.browser.get(f'/reviews/{proof}')
        self.assertEqual(review.status, 200)
        player = re.search(r'<audio[^>]+src="([^"]+)"', review.text)
        self.assertIsNotNone(player)
        downstream = {'samples': wav_samples(self.browser.get(player.group(1)).body),
                      'clipped': self.clipping(f'/reviews/{proof}')}
        self.assertEqual(downstream, expected)
        evidence = {'case_id': 'v3', 'input': {'voice': [80, 70], 'bed': [40], 'starts': [0, 0]},
                    'expected': expected, 'actual': actual, 'downstream_expected': expected,
                    'downstream_actual': downstream, 'code_paths': ['rendering/mix.py', 'rendering/peaks.py',
                    'rendering/proofs.py', 'review/workbench.py'],
                    'oracle': '逐样手算 80+40=120、70+0=70，仅位置 0 经限幅改写。'}
        print('POINTWISE_SCENARIO ' + json.dumps(evidence, ensure_ascii=False, sort_keys=True))

    def test_v3_zero_gap(self):
        proof = self.mixed_case([30, 20], [10], voice_start=1, bed_start=4)
        self.assertEqual(wav_samples(self.mix_wav(proof)), [0, 30, 20, 0, 10])
        self.assertEqual(self.clipping(f'/proofs/{proof}'), [])

    def test_v3_sum_before_clip(self):
        proof = self.mixed_case([80, 120, 70], [40, -30])
        self.assertEqual(wav_samples(self.mix_wav(proof)), [100, 90, 70])
        self.assertEqual(self.clipping(f'/proofs/{proof}'), [0])

    def test_v3_exact_limit(self):
        proof = self.mixed_case([80, 60], [40, 40])
        self.assertEqual(wav_samples(self.mix_wav(proof)), [100, 100])
        self.assertEqual(self.clipping(f'/proofs/{proof}'), [0])
        self.assertEqual(self.clipping(f'/reviews/{proof}'), [0])

    def test_v3_negative_clip(self):
        proof = self.mixed_case([-80, -60], [-40, -40])
        self.assertEqual(wav_samples(self.mix_wav(proof)), [-100, -100])
        self.assertEqual(self.clipping(f'/proofs/{proof}'), [0])

    def test_v3_unknown_revision_creates_no_proof(self):
        before = self.browser.get('/reviews').text
        self.assertEqual(self.browser.post('/proofs', revision=999).status, 404)
        self.assertEqual(self.browser.get('/reviews').text, before)
        self.assertEqual(self.browser.get('/proofs/999/audio').status, 404)

    def test_v5_muted_proof_and_decision(self):
        voice = self.take([80, 70], '对白')
        bed = self.take([40], '伴声')
        initial = self.draft(voice, bed=bed)
        revision = location_id(self.browser.post('/accompaniment', program='P', seen=initial, enabled=0))
        proof = self.proof(revision)
        self.assertEqual(wav_samples(self.mix_wav(proof)), [80, 70])
        self.assertEqual(self.clipping(f'/reviews/{proof}'), [])
        queue = self.browser.get('/reviews').text
        self.assertIn(f'固定稿 #{proof}</a> · P · 待审', queue)
        approval = self.decision(proof)
        view = self.browser.get(f'/reviews/{proof}').text
        self.assertIn(f'核准 #{approval} · 所审固定稿 #{proof}', view)
        self.assertIn(f'固定稿 #{proof}</a> · P · 已通过', self.browser.get('/reviews').text)

    def test_v5_mute_restore_keeps_choice_and_uses_new_proofs(self):
        voice = self.take([80, 70], '对白')
        bed = self.take([40, 40, 40], '伴声')
        start = self.draft(voice, bed=bed, bed_start=1)
        muted = location_id(self.browser.post('/accompaniment', program='P', seen=start, enabled=0))
        restored = location_id(self.browser.post('/accompaniment', program='P', seen=muted, enabled=1))
        proofs = [self.proof(revision) for revision in (start, muted, restored)]
        self.assertEqual(len(set(proofs)), 3)
        self.assertEqual([wav_samples(self.mix_wav(number)) for number in proofs],
                         [[80, 100, 40, 40], [80, 70], [80, 100, 40, 40]])
        self.assertIn(f'录段 #{bed}</a> 伴声 · 起点 1 · 3 样值 · 关闭',
                      self.browser.get(f'/proofs/{proofs[1]}').text)
        self.assertIn(f'录段 #{bed}</a> 伴声 · 起点 1 · 3 样值 · 启用',
                      self.browser.get(f'/proofs/{proofs[2]}').text)
        self.assertEqual(len({self.decision(number) for number in proofs}), 3)
        no_bed = self.draft(voice, seen=restored)
        self.assertEqual(self.browser.post('/accompaniment', program='P', seen=no_bed, enabled=1).status, 422)
        self.assertIn(f'现稿修订 #{no_bed}', self.browser.get('/draft?program=P').text)

    def test_v5_same_revision_returns_same_snapshot_after_edit(self):
        voice = self.take([80])
        revision = self.draft(voice)
        proof = self.proof(revision)
        wav = self.mix_wav(proof)
        detail = self.browser.get(f'/proofs/{proof}').text
        edited = self.draft(voice, seen=revision, voice_start=2)
        self.assertEqual(self.proof(revision), proof)
        self.assertNotEqual(self.proof(edited), proof)
        self.assertEqual(self.mix_wav(proof), wav)
        self.assertEqual(self.browser.get(f'/proofs/{proof}').text, detail)

    def test_v5_final_decision_is_first_decision(self):
        proof = self.proof(self.draft(self.take([8])))
        first = self.decision(proof, note='第一份意见')
        second = self.decision(proof, 'return', '后来退改')
        self.assertEqual(second, first)
        view = self.browser.get(f'/reviews/{proof}').text
        self.assertEqual(view.count('data-decision-id='), 1)
        self.assertIn('第一份意见', view)
        self.assertNotIn('后来退改', view)

    def test_v5_unknown_proof(self):
        self.assertEqual(self.browser.get('/reviews/999').status, 404)
        self.assertEqual(self.browser.post('/reviews/999', kind='approve', note='无此稿').status, 404)

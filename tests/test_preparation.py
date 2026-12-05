import re

from tests.support import WorkbenchTest, make_wav, wav_samples


class PreparationTests(WorkbenchTest):
    def test_v1_register_audition_and_place_two_tracks(self):
        voice = self.take([80, 70], '排练甲')
        bed = self.take([40], '固定伴声')
        for take, source, samples in ((voice, '排练甲', [80, 70]), (bed, '固定伴声', [40])):
            with self.subTest(take=take):
                view = self.browser.get(f'/sources/{take}')
                self.assertEqual(view.status, 200)
                self.assertIn(source, view.text)
                self.assertIn(f'{len(samples)} 样值', view.text)
                self.assertIn(f'src="/sources/{take}/audio"', view.text)
                audio = self.browser.get(f'/sources/{take}/audio')
                self.assertEqual(audio.status, 200)
                self.assertEqual(audio.headers['content-type'], 'audio/wav')
                self.assertEqual(wav_samples(audio.body), samples)
        revision = self.draft(voice, bed=bed, voice_start=1, bed_start=3)
        view = self.browser.get('/draft?program=P')
        self.assertIn(f'现稿修订 #{revision}', view.text)
        self.assertIn(f'录段 #{voice}</a> 排练甲 · 起点 1', view.text)
        self.assertIn(f'录段 #{bed}</a> 固定伴声 · 起点 3', view.text)
        self.assertIn('action="/proofs"', view.text)

    def test_v1_distinct_takes_keep_identity(self):
        first = self.take([80, 70], '演员甲')
        second = self.take([80, 70], '演员丙')
        self.assertNotEqual(first, second)
        directory = self.browser.get('/recordings?program=P').text
        self.assertIn(f'data-take-id="{first}"', directory)
        self.assertIn(f'data-take-id="{second}"', directory)
        for number, label in ((first, '演员甲'), (second, '演员丙')):
            self.assertIn(label, self.browser.get(f'/sources/{number}').text)
            self.assertEqual(wav_samples(self.browser.get(f'/sources/{number}/audio').body), [80, 70])
        revision = self.draft(second)
        view = self.browser.get(f'/revisions/{revision}').text
        self.assertIn(f'录段 #{second}</a> 演员丙', view)
        self.assertNotIn(f'href="/sources/{first}"', view)

    def test_v1_unknown_source(self):
        self.assertEqual(self.browser.get('/sources/999/audio').status, 404)
        self.assertEqual(self.browser.get('/sources/999').status, 404)

    def test_v1_cross_program(self):
        voice = self.take([80], '本节目原声')
        bed = self.take([40], '本节目伴声')
        outside = self.take([15], '另一节目伴声', program='Q')
        revision = self.draft(voice, bed=bed)
        candidates = self.browser.get('/draft?program=P').text
        self.assertNotIn('另一节目伴声', candidates)
        response = self.draft_submission(voice, bed=outside, seen=revision)
        self.assertEqual(response.status, 422)
        self.assertIn('伴声录段不属于节目 P', response.text)
        after = self.browser.get('/draft?program=P').text
        self.assertIn(f'现稿修订 #{revision}', after)
        self.assertIn(f'录段 #{bed}</a> 本节目伴声', after)
        self.assertNotIn('另一节目伴声', after)

    def test_v1_invalid_start(self):
        voice = self.take([10])
        revision = self.draft(voice)
        for invalid in ('-1', '1.5', '2junk', '4294967295'):
            with self.subTest(invalid=invalid):
                response = self.draft_submission(voice, seen=revision, voice_start=invalid)
                self.assertEqual(response.status, 422)
                self.assertIn(f'现稿修订 #{revision}', self.browser.get('/draft?program=P').text)

    def test_v2_empty_take_does_not_add_catalog_entry(self):
        voice = self.take([1], '已有录段')
        before = self.browser.get('/recordings?program=P').text
        response = self.browser.upload('P', '空录段', make_wav([]))
        self.assertEqual(response.status, 422)
        self.assertIn('没有有效 PCM 帧', response.text)
        self.assertEqual(self.browser.get('/recordings?program=P').text, before)
        self.assertIn(f'data-take-id="{voice}"', before)

    def test_v2_invalid_format_preserves_catalog_and_candidates(self):
        self.take([1], '已登记')
        directory = self.browser.get('/recordings?program=P').text
        draft = self.browser.get('/draft?program=P').text
        invalid_wavs = (make_wav([1, 2], sample_rate=8000), make_wav([1, 2], width=2),
                        make_wav([1, 2], channels=2), make_wav([1, 2])[:-1])
        for index, wav in enumerate(invalid_wavs):
            with self.subTest(index=index):
                self.assertEqual(self.browser.upload('P', f'损坏录段 {index}', wav).status, 422)
                self.assertEqual(self.browser.get('/recordings?program=P').text, directory)
                self.assertEqual(self.browser.get('/draft?program=P').text, draft)
        valid = self.take([2], '后续有效录段')
        after = self.browser.get('/recordings?program=P').text
        self.assertEqual(len(re.findall('data-take-id=', after)), 2)
        self.assertIn(f'data-take-id="{valid}"', after)

    def test_v4_stale_form_returns_current_and_preserves_history(self):
        voice = self.take([80], '甲')
        bed = self.take([10], '伴声')
        initial = self.draft(voice, bed=bed)
        old_page = self.browser.get('/draft?program=P').text
        self.assertIn(f'name="seen" value="{initial}"', old_page)
        first_save = self.draft(voice, bed=bed, seen=initial, voice_start=2)
        stale = self.draft_submission(voice, bed=bed, seen=initial, voice_start=9)
        self.assertEqual(stale.status, 409)
        self.assertIn(f'现稿修订 #{first_save}', stale.text)
        self.assertIn('甲 · 起点 2', stale.text)
        self.assertNotIn('甲 · 起点 9', stale.text)
        empty = self.draft_submission(voice, bed=bed)
        self.assertEqual(empty.status, 409)
        stale_switch = self.browser.post('/accompaniment', program='P', seen=initial, enabled=0)
        self.assertEqual(stale_switch.status, 409)
        saved = self.browser.get('/draft?program=P').text
        self.assertIn(f'现稿修订 #{first_save}', saved)
        self.assertIn('伴声 · 起点 0 · 1 样值 · 启用', saved)
        self.assertIn('甲 · 起点 0', self.browser.get(f'/revisions/{initial}').text)
        self.assertEqual(self.browser.get(f'/revisions/{first_save + 1}').status, 404)

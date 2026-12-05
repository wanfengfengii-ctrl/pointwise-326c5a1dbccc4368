import struct
import unittest

from recordings.pcm import PcmFormatError, decode_pcm_wav, encode_pcm_wav
from tests.support import make_wav, wav_samples


class PcmTests(unittest.TestCase):
    def test_declared_format_and_odd_or_even_frames(self):
        for samples in ([-128], [0, 127], [-128, 0, 127]):
            with self.subTest(samples=samples):
                self.assertEqual(decode_pcm_wav(make_wav(samples)), tuple(samples))
                self.assertEqual(wav_samples(encode_pcm_wav(samples)), samples)

    def test_padded_non_audio_chunk_preserves_pcm_axis(self):
        original = make_wav([80, -1, 127])
        after_header = original[8:36] + b'JUNK' + struct.pack('<I', 3) + b'abc\0' + original[36:] + b'\0'
        padded = b'RIFF' + struct.pack('<I', len(after_header)) + after_header
        self.assertEqual(decode_pcm_wav(padded), (80, -1, 127))

    def test_container_and_data_sizes_are_checked_separately(self):
        valid = make_wav([4, 8])
        invalid = (valid[:-1], valid[:40] + struct.pack('<I', 4) + valid[44:],
                   valid[:34] + struct.pack('<H', 7) + valid[36:])
        for raw in invalid:
            with self.subTest(raw=raw):
                with self.assertRaises(PcmFormatError):
                    decode_pcm_wav(raw)

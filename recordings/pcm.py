from io import BytesIO
from struct import unpack_from
import wave


SAMPLE_RATE = 16_000
SAMPLE_WIDTH = 1
PCM_BIAS = 128
MAX_WAV_FRAMES = (2**32 - 1) - 36


class PcmFormatError(ValueError):
    pass


def decode_pcm_wav(raw: bytes) -> tuple[int, ...]:
    if len(raw) < 12 or raw[:4] != b'RIFF' or raw[8:12] != b'WAVE':
        raise PcmFormatError('需要 RIFF PCM WAV')
    if unpack_from('<I', raw, 4)[0] != len(raw) - 8:
        raise PcmFormatError('WAV 容器长度与实际字节数不符')

    position = 12
    format_seen = False
    frames = None
    while position < len(raw):
        if len(raw) - position < 8:
            raise PcmFormatError('WAV 块头不完整')
        chunk_id = raw[position:position + 4]
        size = unpack_from('<I', raw, position + 4)[0]
        start = position + 8
        end = start + size
        if end > len(raw):
            raise PcmFormatError('WAV 块内容不完整')
        if chunk_id == b'fmt ':
            if format_seen or size < 16:
                raise PcmFormatError('WAV 格式块不完整或重复')
            fields = unpack_from('<HHIIHH', raw, start)
            if fields != (1, 1, SAMPLE_RATE, SAMPLE_RATE, SAMPLE_WIDTH, 8):
                raise PcmFormatError('录段须为 16000 Hz、单声道、8 位整数 PCM')
            format_seen = True
        elif chunk_id == b'data':
            if not format_seen or frames is not None:
                raise PcmFormatError('WAV 数据块顺序无效或重复')
            frames = memoryview(raw)[start:end]
        # A final odd chunk may be unpadded in files from Python's wave writer.
        position = end if end == len(raw) else end + (size % 2)

    if not frames:
        raise PcmFormatError('录段没有有效 PCM 帧')
    return tuple(value - PCM_BIAS for value in frames)


def encode_pcm_wav(samples) -> bytes:
    try:
        frames = bytes(value + PCM_BIAS for value in samples)
    except (ValueError, TypeError) as exc:
        raise PcmFormatError('整数 PCM 样值超出 8 位范围') from exc
    if len(frames) > MAX_WAV_FRAMES:
        raise PcmFormatError('PCM 长度超出 WAV 可表示范围')
    output = BytesIO()
    with wave.open(output, 'wb') as stream:
        stream.setnchannels(1)
        stream.setsampwidth(SAMPLE_WIDTH)
        stream.setframerate(SAMPLE_RATE)
        stream.writeframes(frames)
    return output.getvalue()

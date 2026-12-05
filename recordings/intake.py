from dataclasses import dataclass

from recordings.catalog import TakeCatalog
from recordings.pcm import PcmFormatError, decode_pcm_wav


@dataclass(frozen=True)
class IntakeReceipt:
    take_id: int
    length: int


class InvalidSource(ValueError):
    pass


def register_take(catalog: TakeCatalog, program: str, source: str, wav: bytes) -> IntakeReceipt:
    program = program.strip()
    source = source.strip()
    if not program or not source:
        raise InvalidSource('节目与来源必填')
    try:
        samples = decode_pcm_wav(wav)
    except PcmFormatError as exc:
        raise InvalidSource(str(exc)) from exc
    take = catalog.add(program, source, samples)
    return IntakeReceipt(take.id, take.length)

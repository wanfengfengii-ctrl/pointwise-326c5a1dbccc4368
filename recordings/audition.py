from dataclasses import dataclass

from recordings.catalog import TakeCatalog
from recordings.pcm import encode_pcm_wav


@dataclass(frozen=True)
class SourceAudition:
    take_id: int
    program: str
    source: str
    length: int
    sample_rate: int
    wav: bytes


def audition_source(catalog: TakeCatalog, take_id: int) -> SourceAudition:
    take = catalog.get(take_id)
    return SourceAudition(take.id, take.program, take.source, take.length,
                          take.sample_rate, encode_pcm_wav(take.samples))

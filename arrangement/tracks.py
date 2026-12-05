from dataclasses import dataclass

from recordings.catalog import SourceTakeNotFound, TakeCatalog
from recordings.pcm import MAX_WAV_FRAMES


@dataclass(frozen=True)
class TrackPlacement:
    take_id: int
    start: int


@dataclass(frozen=True)
class TrackLayout:
    voice: TrackPlacement
    accompaniment: TrackPlacement | None
    accompaniment_enabled: bool


class TrackInputError(ValueError):
    pass


def validate_track_layout(catalog: TakeCatalog, program: str, layout: TrackLayout):
    if layout.voice is None:
        raise TrackInputError('必选原声录段')
    if layout.accompaniment is None and layout.accompaniment_enabled:
        raise TrackInputError('未选择伴声录段')
    for label, placement in (('原声', layout.voice), ('伴声', layout.accompaniment)):
        if placement is None:
            continue
        if type(placement.start) is not int or placement.start < 0:
            raise TrackInputError(f'{label}起点须为非负整数采样号')
        try:
            take = catalog.get(placement.take_id)
        except SourceTakeNotFound as exc:
            raise TrackInputError(f'{label}录段不存在') from exc
        if take.program != program:
            raise TrackInputError(f'{label}录段不属于节目 {program}')
        if placement.start + take.length > MAX_WAV_FRAMES:
            raise TrackInputError(f'{label}结束位置超出 WAV 可表示范围')

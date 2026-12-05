from dataclasses import dataclass

from arrangement.tracks import TrackLayout, TrackPlacement
from rendering.peaks import limit_sample


@dataclass(frozen=True)
class MixedAudio:
    samples: tuple[int, ...]
    clipped_positions: tuple[int, ...]


def _contribution(position, start, samples):
    index = position - start
    if 0 <= index < len(samples):
        return samples[index]
    return 0


def render_mix(layout: TrackLayout, voice_samples: tuple[int, ...],
               accompaniment_samples: tuple[int, ...] = ()) -> MixedAudio:
    voice: TrackPlacement = layout.voice
    bed = layout.accompaniment if layout.accompaniment_enabled else None
    bed_start = bed.start if bed else 0
    bed_samples = accompaniment_samples if bed else ()
    end = voice.start + len(voice_samples)
    if bed:
        end = max(end, bed_start + len(bed_samples))
    samples = []
    clipped = []
    for position in range(end):
        total = (_contribution(position, voice.start, voice_samples)
                 + _contribution(position, bed_start, bed_samples))
        result, changed = limit_sample(total)
        samples.append(result)
        if changed:
            clipped.append(position)
    return MixedAudio(tuple(samples), tuple(clipped))

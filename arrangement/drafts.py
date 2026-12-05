from dataclasses import dataclass, replace

from arrangement.revisions import DraftRevision, RevisionStore
from arrangement.tracks import TrackInputError, TrackLayout, validate_track_layout
from recordings.catalog import TakeCatalog
from workbench_db import atomic_write


@dataclass(frozen=True)
class DraftCommand:
    program: str
    seen: int | None
    layout: TrackLayout


def save_draft(store: RevisionStore, catalog: TakeCatalog, command: DraftCommand) -> DraftRevision:
    program = command.program.strip()
    if not program:
        raise TrackInputError('节目号必填')
    with atomic_write(store.connection):
        store.check_seen(program, command.seen)
        validate_track_layout(catalog, program, command.layout)
        return store.save_next(program, command.seen, command.layout)


def set_accompaniment_enabled(store: RevisionStore, catalog: TakeCatalog,
                              program: str, seen: int | None, enabled: bool) -> DraftRevision:
    program = program.strip()
    with atomic_write(store.connection):
        current = store.check_seen(program, seen)
        if current is None or current.layout.accompaniment is None:
            raise TrackInputError('当前工作稿未选择伴声')
        layout = replace(current.layout, accompaniment_enabled=enabled)
        return save_draft(store, catalog, DraftCommand(program, seen, layout))

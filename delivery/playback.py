from delivery.archive import IssueArchive, IssuedMix


def lookup_issued_mix(archive: IssueArchive, issue_id: int) -> IssuedMix:
    return archive.get(issue_id)


def play_issued_mix(archive: IssueArchive, issue_id: int) -> bytes:
    return lookup_issued_mix(archive, issue_id).wav

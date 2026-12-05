"""等长换版补片的文件格式、制作与独立核验。

补片由馆台交片页 ``GET /issue/patch`` 下载，接班机通过
``POST /handoff/patch`` 载入。文件只携带两版之间真正变化的样值
（位置 + 新的 8 位 PCM 字节）、两版交片原号、节目与样值数，以及
两版 WAV/PCM 的 SHA-256 校验依据和签存出处。

线格式是一行固定标识加一个 UTF-8 JSON 信封；摘要覆盖除 ``digest``
外的全部字段，任何对补片内容的改动都会在接班机核验时暴露。
"""

from dataclasses import dataclass
import hashlib
import json

from recordings.pcm import PCM_BIAS, decode_pcm_wav

PATCH_FORMAT = 'huaisheng-handoff-patch'
PATCH_VERSION = 1
MAGIC = b'HUISHENG-HANDOFF-PATCH/1\n'
DIGEST_DOMAIN = b'huaisheng-handoff-patch-digest/1\n'


class PatchError(ValueError):
    """补片格式或内容相关错误的基类。"""


class PatchFormatError(PatchError):
    """来件无法识读为补片（HTTP 400）。"""


class PatchVerificationError(PatchError):
    """补片可识读但摘要/内容核对失败（HTTP 409，补片损坏）。"""


class PatchEligibilityError(PatchError):
    """两份交片不满足同节目、等长、不同号的制作条件（HTTP 409）。"""


@dataclass(frozen=True)
class PatchEvidence:
    issue: int
    program: str
    revision: int | None
    proof: int | None
    approval: int | None
    wav_sha256: str
    pcm_sha256: str


@dataclass(frozen=True)
class Patch:
    program: str
    old_issue: int
    new_issue: int
    sample_count: int
    positions: tuple[int, ...]
    new_pcm: tuple[int, ...]
    old_evidence: PatchEvidence
    new_evidence: PatchEvidence
    digest: str

    @property
    def change_count(self) -> int:
        return len(self.positions)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')


def pcm_bytes_from_wav(wav: bytes) -> bytes:
    return bytes(sample + PCM_BIAS for sample in decode_pcm_wav(wav))


def _evidence(issue_id: int, program: str, wav: bytes, refs: dict | None) -> PatchEvidence:
    pcm = pcm_bytes_from_wav(wav)
    refs = refs or {}
    return PatchEvidence(
        issue=issue_id,
        program=program,
        revision=refs.get('revision'),
        proof=refs.get('proof'),
        approval=refs.get('approval'),
        wav_sha256=sha256_hex(wav),
        pcm_sha256=sha256_hex(pcm),
    )


def _digest(envelope: dict) -> str:
    payload = {key: value for key, value in envelope.items() if key != 'digest'}
    return sha256_hex(DIGEST_DOMAIN + canonical_json(payload))


def build_patch_bytes(*, program: str, old_issue: int, new_issue: int,
                      old_wav: bytes, new_wav: bytes,
                      old_refs: dict | None = None,
                      new_refs: dict | None = None) -> bytes:
    """从两份已签交片制作补片文件字节。

    调用方须先确认两号不同、节目相同、样值数相同；这里仍独立复核。
    """
    if old_issue == new_issue:
        raise PatchEligibilityError('补片须选择两份不同的交片原号')
    old_samples = decode_pcm_wav(old_wav)
    new_samples = decode_pcm_wav(new_wav)
    if program.strip() == '' or old_issue < 1 or new_issue < 1:
        raise PatchEligibilityError('补片号码或节目无效')
    if len(old_samples) != len(new_samples):
        raise PatchEligibilityError(
            f'两份交片样值数不同（{len(old_samples)} 与 {len(new_samples)}），不能制作等长补片')
    old_evidence = _evidence(old_issue, program, old_wav, old_refs)
    new_evidence = _evidence(new_issue, program, new_wav, new_refs)
    positions = [index for index, (old, new) in enumerate(zip(old_samples, new_samples)) if old != new]
    new_pcm = [new_samples[index] + PCM_BIAS for index in positions]
    envelope = {
        'format': PATCH_FORMAT,
        'version': PATCH_VERSION,
        'program': program,
        'old_issue': old_issue,
        'new_issue': new_issue,
        'sample_count': len(old_samples),
        'positions': positions,
        'new_pcm': new_pcm,
        'old': _evidence_dict(old_evidence),
        'new': _evidence_dict(new_evidence),
    }
    envelope['digest'] = _digest(envelope)
    return MAGIC + json.dumps(envelope, ensure_ascii=False, indent=2, sort_keys=True).encode('utf-8') + b'\n'


def _evidence_dict(evidence: PatchEvidence) -> dict:
    return {
        'issue': evidence.issue,
        'program': evidence.program,
        'revision': evidence.revision,
        'proof': evidence.proof,
        'approval': evidence.approval,
        'wav_sha256': evidence.wav_sha256,
        'pcm_sha256': evidence.pcm_sha256,
    }


def _evidence_from_dict(value: object, *, label: str) -> PatchEvidence:
    if not isinstance(value, dict):
        raise PatchFormatError(f'补片 {label} 校验依据缺失')
    try:
        return PatchEvidence(
            issue=int(value['issue']),
            program=str(value['program']),
            revision=_optional_int(value.get('revision')),
            proof=_optional_int(value.get('proof')),
            approval=_optional_int(value.get('approval')),
            wav_sha256=str(value['wav_sha256']),
            pcm_sha256=str(value['pcm_sha256']),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PatchFormatError(f'补片 {label} 校验依据格式错误') from exc


def _optional_int(value) -> int | None:
    if value is None:
        return None
    return int(value)


def parse_patch_file(raw: bytes | bytearray) -> Patch:
    """识读并做摘要自检。

    缺少补片标识或结构完全无法识读时抛 :class:`PatchFormatError`（400）；
    标识可辨但 JSON/摘要/字段内容核对失败时抛
    :class:`PatchVerificationError`（409，补片损坏）。
    """
    if not isinstance(raw, (bytes, bytearray)) or len(raw) == 0:
        raise PatchFormatError('补片文件为空')
    raw = bytes(raw)
    if not raw.startswith(MAGIC):
        raise PatchFormatError('来件不是本班制作的补片文件')
    try:
        envelope = json.loads(raw[len(MAGIC):].decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise PatchVerificationError('补片内容无法识读，可能已损坏或被改动') from exc
    if not isinstance(envelope, dict):
        raise PatchFormatError('补片信封格式错误')
    if envelope.get('format') != PATCH_FORMAT or envelope.get('version') != PATCH_VERSION:
        raise PatchFormatError('补片格式或版本不受支持')
    try:
        digest = str(envelope['digest'])
    except KeyError as exc:
        raise PatchVerificationError('补片缺少摘要校验依据') from exc
    if _digest(envelope) != digest:
        raise PatchVerificationError('补片摘要校验失败，文件可能已损坏或被改动')

    try:
        positions = tuple(int(value) for value in envelope['positions'])
        new_pcm = tuple(int(value) for value in envelope['new_pcm'])
        patch = Patch(
            program=str(envelope['program']),
            old_issue=int(envelope['old_issue']),
            new_issue=int(envelope['new_issue']),
            sample_count=int(envelope['sample_count']),
            positions=positions,
            new_pcm=new_pcm,
            old_evidence=_evidence_from_dict(envelope['old'], label='旧版'),
            new_evidence=_evidence_from_dict(envelope['new'], label='新版'),
            digest=digest,
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise PatchFormatError('补片字段格式错误') from exc
    if not _structure_sane(patch):
        raise PatchVerificationError('补片变更数据结构无效，可能已损坏')
    return patch


def _structure_sane(patch: Patch) -> bool:
    if not patch.program or patch.old_issue < 1 or patch.new_issue < 1:
        return False
    if patch.sample_count <= 0:
        return False
    if len(patch.positions) != len(patch.new_pcm):
        return False
    if len(set(patch.positions)) != len(patch.positions):
        return False
    if any(not (0 <= position < patch.sample_count) for position in patch.positions):
        return False
    if any(not (0 <= byte <= 255) for byte in patch.new_pcm):
        return False
    if list(patch.positions) != sorted(patch.positions):
        return False
    if patch.old_evidence.issue != patch.old_issue or patch.new_evidence.issue != patch.new_issue:
        return False
    if patch.old_evidence.program != patch.program or patch.new_evidence.program != patch.program:
        return False
    if not _is_sha256_hex(patch.old_evidence.wav_sha256) or not _is_sha256_hex(patch.new_evidence.wav_sha256):
        return False
    if not _is_sha256_hex(patch.old_evidence.pcm_sha256) or not _is_sha256_hex(patch.new_evidence.pcm_sha256):
        return False
    return True


def _is_sha256_hex(value: str) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(ch in '0123456789abcdef' for ch in value)


def apply_changes(base_pcm: bytes, patch: Patch) -> bytes:
    """把补片的新样值按位置叠到底版 PCM 上，返回新片 PCM 字节。"""
    result = bytearray(base_pcm)
    for position, byte in zip(patch.positions, patch.new_pcm):
        result[position] = byte
    return bytes(result)

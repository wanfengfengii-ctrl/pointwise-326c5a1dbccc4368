"""馆台交片页的等长换版补片下载入口。"""

from delivery.archive import IssueArchive
from handoff_patch import PatchEligibilityError, build_patch_bytes
from recordings.pcm import decode_pcm_wav
from workbench_web import InvalidForm, Response, error_page, form_number


def _single_number(query: dict, field: str) -> int:
    values = query.get(field)
    if not values:
        raise InvalidForm(f'{field} 须为交片号')
    if len(values) != 1:
        raise InvalidForm(f'{field} 只能填写一个号码')
    return form_number({field: values[0]}, field)


def issue_patch_response(archive: IssueArchive, query: dict) -> Response:
    """``GET /issue/patch?old=id&new=id``：制作并下载补片。

    号码格式错返回 400；未知交片号由调用方的 ``IssueNotFound`` 兜底为 404；
    非同节目、非等长或同号返回 409。
    """
    try:
        old_id = _single_number(query, 'old')
        new_id = _single_number(query, 'new')
    except InvalidForm as exc:
        return error_page(400, f'补片号码格式错误：{exc}')

    # archive.get 对未知号抛 IssueNotFound，由 delivery.server 统一转 404。
    old_issue = archive.get(old_id)
    new_issue = archive.get(new_id)
    try:
        if old_id == new_id:
            raise PatchEligibilityError('补片须选择两份不同的已签交片')
        if old_issue.manifest.program != new_issue.manifest.program:
            raise PatchEligibilityError(
                f'交片 #{old_id} 属于节目 {old_issue.manifest.program}，'
                f'交片 #{new_id} 属于节目 {new_issue.manifest.program}，不能跨节目制作补片')
        old_samples = decode_pcm_wav(old_issue.wav)
        new_samples = decode_pcm_wav(new_issue.wav)
        if len(old_samples) != len(new_samples):
            raise PatchEligibilityError(
                f'交片 #{old_id} 为 {len(old_samples)} 样值，交片 #{new_id} 为 {len(new_samples)} 样值，'
                '两份须等长才能换版')
        body = build_patch_bytes(
            program=old_issue.manifest.program,
            old_issue=old_id,
            new_issue=new_id,
            old_wav=old_issue.wav,
            new_wav=new_issue.wav,
            old_refs={'revision': old_issue.manifest.revision_id,
                      'proof': old_issue.manifest.proof_id,
                      'approval': old_issue.manifest.approval_id},
            new_refs={'revision': new_issue.manifest.revision_id,
                      'proof': new_issue.manifest.proof_id,
                      'approval': new_issue.manifest.approval_id},
        )
    except PatchEligibilityError as exc:
        return error_page(409, str(exc))
    filename = f'huisheng-patch-{old_id}-to-{new_id}.hspatch'
    return Response(
        200, body, 'application/octet-stream',
        (('Content-Disposition', f'attachment; filename="{filename}"'),
         ('X-Patch-Format', 'huaisheng-handoff-patch/1')))

import argparse
import json
from pathlib import Path

from arrangement.drafts import DraftCommand, save_draft
from arrangement.tracks import TrackLayout, TrackPlacement
from delivery.issue import issue_mix
from delivery.playback import lookup_issued_mix
from delivery.server import open_workbench
from recordings.intake import register_take
from recordings.pcm import decode_pcm_wav, encode_pcm_wav
from rendering.proofs import freeze_proof
from review.decisions import record_decision
from workbench_db import atomic_write


def read_sample(name):
    if name not in ('short', 'listenable'):
        raise ValueError('未知样例')
    path = Path(__file__).with_name('samples') / f'{name}.json'
    return json.loads(path.read_text(encoding='utf-8'))


def seed_workbench(desk, sample_name='listenable'):
    connection = desk.connection
    with atomic_write(connection):
        marker = connection.execute("SELECT name FROM sqlite_schema WHERE name = 'demo_seed'").fetchone()
        if marker is not None:
            existing = connection.execute('SELECT issue_id FROM demo_seed WHERE singleton = 1').fetchone()
            if existing is not None:
                return desk.archive.get(existing['issue_id']).id
        if desk.takes.list_programs():
            return None

        sample = read_sample(sample_name)
        program = sample['program']
        take_ids = {}
        for key, raw in sample['takes'].items():
            samples = raw['pattern'] * raw['repeat']
            receipt = register_take(desk.takes, program, raw['source'], encode_pcm_wav(samples))
            take_ids[key] = receipt.take_id
        layout = TrackLayout(TrackPlacement(take_ids['a'], 0), TrackPlacement(take_ids['bed'], 0), True)
        revision = save_draft(desk.revisions, desk.takes, DraftCommand(program, None, layout))
        proof = freeze_proof(desk.proofs, desk.revisions, desk.takes, revision.id)
        approval = record_decision(desk.decisions, desk.proofs, proof.id, 'approve', '旧交片整稿核准')
        issued = issue_mix(desk.archive, desk.proofs, desk.decisions, proof.id, approval.id)
        connection.execute('''CREATE TABLE IF NOT EXISTS demo_seed (
            singleton INTEGER PRIMARY KEY CHECK(singleton = 1),
            issue_id INTEGER NOT NULL REFERENCES issued_mixes(id)
        )''')
        connection.execute('INSERT INTO demo_seed(singleton, issue_id) VALUES (1, ?)', (issued.id,))
        return issued.id


def _show_short_demo(desk, issued):
    manifest = issued.manifest
    proof = desk.proofs.get(manifest.proof_id)
    sample = read_sample('short')
    expected = {'samples': [100, 70], 'clipped': [0]}
    actual = {'samples': list(decode_pcm_wav(proof.wav)), 'clipped': list(proof.clipped_positions)}
    downstream_expected = {'samples': [100, 70], 'voice': '甲 · 排练原声', 'bed': '固定伴声',
                           'same_wav': True, 'approved_proof': proof.id}
    approval = desk.decisions.get(manifest.approval_id)
    downstream = {'samples': list(decode_pcm_wav(issued.wav)), 'voice': manifest.voice.source,
                  'bed': manifest.accompaniment.source, 'same_wav': issued.wav == proof.wav,
                  'approved_proof': approval.proof_id}
    if actual != expected or downstream != downstream_expected or approval.kind != 'approve':
        raise RuntimeError('短样例固定稿或交片结果不符')
    evidence = {'case_id': 'v3', 'input': {'voice': sample['takes']['a']['pattern'],
                'bed': sample['takes']['bed']['pattern'], 'starts': [0, 0]}, 'expected': expected,
                'actual': actual, 'downstream_expected': downstream_expected, 'downstream_actual': downstream,
                'code_paths': ['rendering/mix.py', 'rendering/peaks.py', 'rendering/proofs.py', 'delivery/issue.py'],
                'oracle': '手算 80+40 越上限得到 100，70+0 保持 70；签存 WAV 须等于已听 WAV。'}
    print('POINTWISE_SCENARIO ' + json.dumps(evidence, ensure_ascii=False, sort_keys=True))


def main(argv=None):
    parser = argparse.ArgumentParser(description='初始化并领取工坊的演示交片')
    parser.add_argument('--db', help='省略时用内存库运行演示')
    parser.add_argument('--sample', choices=('short', 'listenable'), default='listenable')
    options = parser.parse_args(argv)
    with open_workbench(options.db or ':memory:') as desk:
        issue_id = seed_workbench(desk, options.sample)
        if issue_id is None:
            print('已有业务记录，跳过演示初始化。')
            return 0
        issued = lookup_issued_mix(desk.archive, issue_id)
        if options.db is None and options.sample == 'short':
            _show_short_demo(desk, issued)
        manifest = issued.manifest
        print(f'交片 #{issued.id} · 固定稿 #{manifest.proof_id} · 核准 #{manifest.approval_id} · '
              f'{len(issued.wav)} 字节 WAV · /issues/{issued.id}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

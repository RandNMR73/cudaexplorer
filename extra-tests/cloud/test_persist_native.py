"""Hosted snapshots preserve complete facts and carry only JSON metadata."""
import contextlib
import errno
import hashlib
import io
import json
import os
import random
import shutil
import time
from types import SimpleNamespace
from pathlib import Path

import pytest

import persist
from lineinfo_split import items
from lineinfo_split.items import heads
from lineinfo_split.serve import tree_record
from lineinfo_split.serve.op_table import op_handler


@pytest.fixture
def state(tmp_path):
    local, volume = tmp_path / 'local', tmp_path / 'volume'
    items.prepare(str(local / 'data'))
    items.ensure_work_layout(str(local / 'work'))
    heads.claim(str(local / 'data'), 'kernel')
    items.publish(str(local / 'data'), 'run', 'r1', {}, {'data.bin': b'private'}, kernel='kernel')
    with heads.update(str(local / 'data'), 'kernel', 'current') as current:
        current['run'] = 'r1'
    return local, volume


def test_snapshot_restores_json_metadata_and_exact_payload_urls(state, tmp_path):
    local, volume = state
    report = persist.mirror(str(local), str(volume), 'full', 16 << 20)
    assert report['changed'] and report['failed'] == 0
    assert not (volume / 'data/store.sqlite').exists()
    assert (volume / persist.MANIFEST).is_file()
    restored = tmp_path / 'restored'
    persist.restore(str(volume), str(restored))
    assert items.export_metadata(str(restored / 'data')) == items.export_metadata(str(local / 'data'))
    rel = os.path.relpath(items.path(str(local / 'data'), 'run', 'r1', 'data.bin'), str(local / 'data'))
    assert Path(items.resolve(str(restored / 'data'), rel)).read_bytes() == b'private'


@pytest.mark.parametrize('existing', [False, True])
def test_compact_save_includes_an_edit_during_the_manifest_read(state, monkeypatch, existing):
    local, volume = state
    args = str(local), str(volume), 'full', 16 << 20
    if existing:
        assert persist.mirror(*args, compact=True)['changed']
    read = persist._read_manifest
    encode = items.database.encode
    encodings = []

    def during_read(root):
        previous = read(root)
        heads.claim(str(local / 'data'), 'latest')
        return previous

    def encoded(document):
        if 'latest' in document.get('kernels', ()):
            encodings.append(document)
        return encode(document)

    with monkeypatch.context() as patch:
        patch.setattr(persist, '_read_manifest', during_read)
        patch.setattr(items.database, 'encode', encoded)
        result = persist.mirror(*args, compact=True)
    assert result['changed'] and not result['failed']
    saved = read(str(volume))
    assert 'latest' in saved['metadata']['kernels']
    assert encodings == [saved['metadata']]
    assert result['written'][persist.MANIFEST] == len(encode(saved['metadata']).encode())
    assert result['signature'] == persist.signature(str(local), 'full', 16 << 20)


def test_manifest_read_failure_never_becomes_a_missing_save(state, monkeypatch):
    local, volume = state
    args = str(local), str(volume), 'full', 16 << 20
    assert persist.mirror(*args, compact=True)['changed']
    before = (volume / persist.MANIFEST).read_bytes()
    heads.claim(str(local / 'data'), 'latest')

    def failed_read(_root):
        raise OSError('Volume read failed')

    monkeypatch.setattr(persist, '_read_manifest', failed_read)
    with pytest.raises(OSError, match='Volume read failed'):
        persist.mirror(*args, compact=True)
    # A bad local payload still takes precedence over a bad Volume read.
    Path(items.path(str(local / 'data'), 'run', 'r1', 'data.bin')).write_bytes(b'changed-size')
    with pytest.raises(items.ItemError, match='immutable payload'):
        persist.mirror(*args, compact=True)
    assert before == (volume / persist.MANIFEST).read_bytes()
    assert not list(volume.parent.glob(volume.name + '.candidate-*'))


def test_compact_log_is_captured_before_creating_the_remote_candidate(state, tmp_path, monkeypatch):
    local, volume = state
    log = local / persist.ACTIVE_CALL_LOG
    log.parent.mkdir()
    original = b'{"n":1}\n'
    addition = b'{"n":2}\n'
    log.write_bytes(original)
    mkdir = os.makedirs

    def during_mkdir(path, *args, **kwargs):
        if str(path).startswith(str(volume) + '.candidate-') and Path(path).parent == volume.parent:
            with log.open('ab') as out:
                out.write(addition)
        return mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, 'makedirs', during_mkdir)
    result = persist.mirror(str(local), str(volume), 'full', 16 << 20, compact=True, defer_log=True)
    assert result['changed'] and result['log_pending'] and not result['failed']
    restored = tmp_path / 'back'
    persist.restore(str(volume), str(restored))
    assert (restored / persist.ACTIVE_CALL_LOG).read_bytes() == original
    assert log.read_bytes() == original + addition


def test_an_existing_candidate_is_never_cleaned_up_by_another_save(state, monkeypatch):
    local, volume = state
    candidate = volume.parent / (volume.name + '.candidate-existing')
    candidate.mkdir()
    (candidate / 'work').write_bytes(b'other save')
    monkeypatch.setattr(persist, 'uuid', SimpleNamespace(uuid4=lambda: SimpleNamespace(hex='existing')))
    with pytest.raises(FileExistsError):
        persist.mirror(str(local), str(volume), 'full', 16 << 20, compact=True, defer_log=True)
    assert (candidate / 'work').read_bytes() == b'other save'
    assert not volume.exists()


def test_failed_candidate_preserves_the_previous_complete_snapshot(state, tmp_path, monkeypatch):
    local, volume = state
    assert persist.mirror(str(local), str(volume), 'full', 16 << 20)['changed']
    before = (volume / persist.MANIFEST).read_bytes()
    items.publish(str(local / 'data'), 'run', 'r2', {}, {'new.bin': b'new private'}, kernel='kernel')
    monkeypatch.setattr(persist, '_copy', lambda *args: (_ for _ in ()).throw(OSError('copy failed')))
    report = persist.mirror(str(local), str(volume), 'full', 16 << 20)
    assert report['failed'] == 1 and not report['changed']
    assert (volume / persist.MANIFEST).read_bytes() == before


def test_head_race_never_promotes_a_torn_candidate(state, monkeypatch):
    local, volume = state
    persist.mirror(str(local), str(volume), 'full', 16 << 20)
    before = (volume / persist.MANIFEST).read_bytes()
    items.publish(str(local / 'data'), 'run', 'r2', {}, {'new.bin': b'new private'}, kernel='kernel')
    actual = persist._copy
    def copy(source, target, mtime=None):
        actual(source, target, mtime)
        with heads.update(str(local / 'data'), 'kernel', 'current') as current:
            current['run'] = 'r2'
    monkeypatch.setattr(persist, '_copy', copy)
    report = persist.mirror(str(local), str(volume), 'full', 16 << 20)
    assert report['snapshot_retry'] and not report['changed']
    assert (volume / persist.MANIFEST).read_bytes() == before


def test_off_deletes_an_invalid_saved_kernel_without_saving_its_replacement(state):
    local, volume = state
    authored = local / 'work/kernel/tree/source.cu'
    authored.parent.mkdir(parents=True)
    authored.write_bytes(b'live authored source')
    persist.mirror(str(local), str(volume), 'full', 16 << 20)
    items.publish(str(local / 'data'), 'run', 'r2', {}, {'new.bin': b'not saved'}, kernel='kernel')
    with heads.update(str(local / 'data'), 'kernel', 'current') as current:
        current['run'] = 'r2'
    items.remove(str(local / 'data'), [('run', 'r1')])
    report = persist.mirror(str(local), str(volume), 'off', 16 << 20)
    assert report['removed_saved_kernels'] == []
    assert (volume / 'work/kernel/tree/source.cu').read_bytes() == b'live authored source'
    manifest = json.loads((volume / persist.MANIFEST).read_text())
    assert manifest['metadata']['items'] == []
    assert manifest['metadata']['kernels'] == ['kernel']
    assert not any(row['name'] == 'current' for row in manifest['metadata']['heads'])
    assert persist.finish_save(str(volume))
    assert not (Path(str(volume) + '.previous')).exists()
    assert not any(path.name == 'new.bin' for path in volume.rglob('*'))


def test_delete_only_candidate_is_not_promoted_after_a_lease_takeover(state, monkeypatch):
    local, volume = state
    assert persist.mirror(str(local), str(volume), 'full', 16 << 20)['changed']
    before = {str(path.relative_to(volume)): path.read_bytes() for path in volume.rglob('*') if path.is_file()}
    items.remove(str(local / 'data'), [('run', 'r1')])
    owned = True
    actual = persist._copy_adjacent

    def staged(source, target):
        nonlocal owned
        actual(source, target)
        owned = False

    monkeypatch.setattr(persist, '_copy_adjacent', staged)
    report = persist.mirror(str(local), str(volume), 'off', 16 << 20, still_mine=lambda: owned)
    assert report['lease_stop'] and not report['changed']
    assert {str(path.relative_to(volume)): path.read_bytes() for path in volume.rglob('*') if path.is_file()} == before
    assert not list(volume.parent.glob('volume.candidate-*'))


def test_authored_include_links_survive_without_copying_external_referents(state, tmp_path):
    local, volume = state
    tree = local / 'work/kernel/tree'
    tree.mkdir(parents=True)
    (tree / 'real.cuh').write_text('authored include')
    (tree / 'include.cuh').symlink_to('real.cuh')
    external = tmp_path / 'external'
    external.mkdir()
    (external / 'secret.cuh').write_text('outside the snapshot')
    (tree / 'external_include').symlink_to(external, target_is_directory=True)
    (tree / 'missing.cuh').symlink_to('../not_present.cuh')
    report = persist.mirror(str(local), str(volume), 'essentials', 16 << 20)
    assert report['failed'] == 0
    manifest = json.loads((volume / persist.MANIFEST).read_text())
    assert not any('secret.cuh' in rel for rel in manifest['files'])
    restored = tmp_path / 'restored'
    persist.restore(str(volume), str(restored))
    copied = restored / 'work/kernel/tree'
    assert os.readlink(copied / 'include.cuh') == 'real.cuh'
    assert os.readlink(copied / 'external_include') == str(external)
    assert os.readlink(copied / 'missing.cuh') == '../not_present.cuh'
    assert (copied / 'real.cuh').read_text() == 'authored include'


@pytest.mark.parametrize('overtaken', [False, True])
def test_periodic_promotion_keeps_adjacent_operator_files_and_links(state, monkeypatch, overtaken):
    local, volume = state
    persist.mirror(str(local), str(volume), 'full', 16 << 20)
    (volume / 'operator.json').write_bytes(b'operator state')
    (volume / 'operator-link').symlink_to('operator.json')
    source = local / 'work/edit.cu'
    source.write_text('edit')
    copy, edits = persist._copy, []

    def edited(src, target, mtime=None):
        copy(src, target, mtime)
        if overtaken and src == str(source) and not edits:
            edits.append(source.write_text('a newer edit'))
    monkeypatch.setattr(persist, '_copy', edited)
    report = persist.mirror(str(local), str(volume), 'full', 16 << 20, rounds=persist.ROUNDS)
    assert report['changed'] and report['failed'] == 0
    assert report.get('source_retries', 0) == overtaken and persist.finish_save(str(volume))
    assert (volume / 'operator.json').read_bytes() == b'operator state'
    assert os.readlink(volume / 'operator-link') == 'operator.json'


def test_a_delete_after_a_failed_volume_commit_reaches_the_saved_copy_at_once(state):
    local, volume = state
    authored = local / 'work/kernel/tree/source.cu'
    authored.parent.mkdir(parents=True)
    authored.write_bytes(b'live authored source')
    persist.mirror(str(local), str(volume), 'full', 16 << 20)
    items.publish(str(local / 'data'), 'run', 'r2', {}, kernel='kernel')
    assert persist.mirror(str(local), str(volume), 'full', 16 << 20)['changed']
    assert Path(str(volume) + '.previous').exists()
    items.remove(str(local / 'data'), [('run', 'r1')])
    deleted = persist.mirror(str(local), str(volume), 'off', 16 << 20)
    assert deleted['changed'] and deleted['removed_saved_kernels'] == []
    # app.sync commits this promoted snapshot before retiring the last confirmed one.
    assert Path(str(volume) + '.previous').exists()
    assert persist.finish_save(str(volume)) and not Path(str(volume) + '.previous').exists()
    assert not persist.mirror(str(local), str(volume), 'off', 16 << 20)['changed']
    manifest = json.loads((volume / persist.MANIFEST).read_text())
    assert manifest['metadata']['kernels'] == ['kernel']
    assert {row['document']['id'] for row in manifest['metadata']['items']} == {'r2'}
    assert not any(row['name'] == 'current' for row in manifest['metadata']['heads'])
    assert (volume / 'work/kernel/tree/source.cu').read_bytes() == b'live authored source'


def test_nonfinite_metrics_survive_a_volume_snapshot_without_pending_churn(state, tmp_path):
    import math
    local, volume = state
    metrics = {'samples': [float('nan'), float('inf'), -float('inf')]}
    items.publish(str(local / 'data'), 'run', 'nonfinite', metrics, kernel='kernel')
    report = persist.mirror(str(local), str(volume), 'full', 16 << 20)
    assert report['failed'] == 0
    assert persist.pending(str(local), str(volume), 'full', 16 << 20) == {'files': 0, 'bytes': 0}
    restored = tmp_path / 'restored-nonfinite'
    persist.restore(str(volume), str(restored))
    values = items.get(str(restored / 'data'), 'run', 'nonfinite')['meta']['samples']
    assert math.isnan(values[0]) and values[1:] == [float('inf'), -float('inf')]


@pytest.mark.parametrize("relative", ["work/k/tree/.detail/constants.cuh", "work/plan_headers/shared.py",
                                      "work/k/tree/runs/headers.h", "work/k/plans/.shared/args.py",
                                      "work/k/tree/a/.b/deep.cuh",
                                      "data/projects/demo.plans/main/.inputs/0a1b/data.h5",
                                      "data/drafts/k/.notes/draft.cu"])
def test_essentials_keeps_the_complete_authored_tree_and_shared_plan_headers(tmp_path, relative):
    local, volume, restored = tmp_path / 'local', tmp_path / 'volume', tmp_path / 'restored'
    data = str(local / 'data')
    items.prepare(data)
    items.ensure_work_layout(str(local / 'work'))
    items.heads.claim(data, 'k')
    source = local / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b'authored input which must survive a restart')
    saved = persist.mirror(str(local), str(volume), 'essentials', 16 << 20)
    assert saved['changed'] and saved['failed'] == 0, saved
    persist.restore(str(volume), str(restored))
    assert (restored / relative).read_bytes() == source.read_bytes()


def test_a_save_skips_only_the_known_scratch_dirs(tmp_path):
    local, volume, restored = tmp_path / 'local', tmp_path / 'volume', tmp_path / 'restored'
    data = str(local / 'data')
    items.prepare(data)
    items.ensure_work_layout(str(local / 'work'))
    items.heads.claim(data, 'k')
    kept = ["work/k/k.cu", "work/k/tree/k.cuh", "work/k/plans/main.toml",
            "data/projects/demo.plans/main/main.toml", "work/.calllog/calls.jsonl"]
    scratch = ["work/k/.ktime_memo/m.json", "work/k/.nvcc_out_ab12/k.cu", "work/k/.calllog/x.jsonl",
               "work/k/plans/.planstage/x.json", "work/k/plans/main.eval.lock",
               "work/k/plans/__pycache__/shared.cpython-312.pyc", "work/k/inlinesass/.op.3/k.cu",
               "work/k/plans/made_up.json.lock", "work/.stages/stage_ledger.jsonl",
               "data/.durability/pending/k/1.json", "data/.proof/k.json.json",
               "data/versions/k/.proof/v_1.cubin.json", "data/projects/demo.json.lock",
               "data/projects/demo.index.json.lock",
               "data/projects/.proj.ab12cd_9.tmp", "data/projects/demo.plans/.planstage/a/main.resolved.json",
               "data/projects/demo.plans/main.eval.lock", "data/projects/demo.plans/t0/main.eval.lock",
               "data/projects/demo.plans/t0/.planstage/main.resolved.json", "work/plan_headers/tree/__pycache__/h.cpython-312.pyc",
               "data/drafts/k/.dr_0123.json.0123456789ab.tmp",
               "work/k/plans/.main.toml.a1b2c3d4.tmp", "work/k/.checkout/co_1/.begun.abc123.tmp",
               "data/drafts/k/.lock", "data/drafts/.erase-0123456789abcdef0123456789abcdef/k.cu",
               "data/projects/.erase-0123456789abcdef0123456789abcdef/demo.json"]
    for relative in kept + scratch:
        source = local / relative
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b'bytes of ' + relative.encode())
    saved = persist.mirror(str(local), str(volume), 'full', 16 << 20)
    assert saved['failed'] == 0, saved
    persist.restore(str(volume), str(restored))
    assert [r for r in kept if not (restored / r).is_file()] == []
    assert [r for r in scratch if (restored / r).exists()] == []
    assert all(persist.classify(r) == 'skip' for r in scratch)


def _kernel_state(tmp_path):
    local = tmp_path / 'local'
    items.prepare(str(local / 'data'))
    items.ensure_work_layout(str(local / 'work'))
    items.heads.claim(str(local / 'data'), 'k')
    return local


def _save_and_restore(local, tmp_path, mode='essentials'):
    volume, restored = tmp_path / 'volume', tmp_path / 'restored'
    saved = persist.mirror(str(local), str(volume), mode, 16 << 20)
    assert saved['changed'] and saved['failed'] == 0, saved
    persist.restore(str(volume), str(restored))
    return restored


@pytest.mark.parametrize("relative", ["work/k/tree/uv.lock", "work/k/tree/Cargo.lock", "work/k/tree/notes.tmp",
                                      "work/k/tree/table.tmp.v1", "work/k/tree/golden.trace.json",
                                      "work/k/tree/.checkout/a.cuh", "work/k/tree/vendor/.products/b.cuh",
                                      "work/k/plans/inputs.tmp", "work/k/plans/main.toml.lock",
                                      "data/projects/gemm.trace.json", "data/drafts/k/.erase-notes/k.cu",
                                      "data/projects/.erase-notes/table.bin",
                                      "work/k/plans/inputs/.planstage/table.bin",
                                      "work/plan_headers/plans/.planstage/constants.py",
                                      "data/projects/demo.plans/main/.inputs/.planstage/table.bin",
                                      "data/projects/demo.plans/.inputs/.planstage/table.bin",
                                      "data/projects/demo.plans/.inputs/main.eval.lock",
                                      "work/k/plans/inputs/main.eval.lock", "work/k/tree/x.tmp.tmp",
                                      "work/k/tree/__pycache__/k.cpython-312.pyc"])
def test_no_name_rule_applies_inside_an_authored_tree(tmp_path, relative):
    local = _kernel_state(tmp_path)
    source = local / relative
    source.parent.mkdir(parents=True, exist_ok=True)
    source.write_bytes(b'authored input, not a runtime lock or a captured trace')
    restored = _save_and_restore(local, tmp_path)
    assert (restored / relative).read_bytes() == source.read_bytes()


@pytest.mark.parametrize("pid", ["gemm.trace", "gemm.tmp.v1"])
def test_a_valid_project_id_survives_an_essentials_save(tmp_path, pid):
    local = _kernel_state(tmp_path)
    status, saved = op_handler('project_save')(SimpleNamespace(data_dir=str(local / 'data')), {
        'id': pid, 'project': {'schema': 'lineinfo-split/project@1', 'name': 'GEMM',
                               'source': '__global__ void k() {}'}})
    assert status == 200 and saved['ok'] and saved['id'] == pid, saved
    restored = _save_and_restore(local, tmp_path)
    status, loaded = op_handler('project_load')(SimpleNamespace(data_dir=str(restored / 'data')), {'id': pid})
    assert status == 200, loaded


@pytest.mark.parametrize("directory", [".checkout", ".building-blocks", ".planstage", "__pycache__"])
def test_a_hidden_source_dir_keeps_the_built_tree_after_a_restore(tmp_path, directory):
    local = _kernel_state(tmp_path)
    (local / f'work/k/tree/{directory}').mkdir(parents=True)
    (local / f'work/k/tree/{directory}/constants.cuh').write_bytes(b'#define SCALE 2\n')
    (local / 'work/k/tree/k.cu').write_bytes(f'#include "{directory}/constants.cuh"\n'.encode())
    cubin = b'synthetic cubin bytes; the tree identity check only hashes them'
    (local / 'work/k/k.cubin').write_bytes(cubin)
    cubin_sha = hashlib.sha256(cubin).hexdigest()
    tree_record.record(str(local / 'work'), 'k', str(local / 'work/k/tree'), cubin_sha)
    restored = _save_and_restore(local, tmp_path)
    assert tree_record.moved(str(restored / 'work'), 'k', str(restored / 'work/k/tree'), cubin_sha) is None


def test_an_unfinished_checkout_still_gates_its_kernel_after_a_restore(tmp_path):
    from lineinfo_split.serve import checkout_ops
    local = _kernel_state(tmp_path)
    marker = local / 'work/k/.checkout/co_0123abcd'
    marker.mkdir(parents=True)
    (local / 'work/k/k.cu').write_bytes(b'// half of the new state\n')
    (marker / 'begun').write_bytes(b'{"schema": "kernelscope/checkout@1", "id": "co_0123abcd", "prev": {}}')
    (marker / 'failed').write_bytes(b'the rollback failed')
    (marker / 'patches.json').write_bytes(b'{"patches": []}')
    for mode in ('essentials', 'full'):
        restored = _save_and_restore(local, tmp_path / mode, mode)
        assert checkout_ops.incomplete_ids(str(restored / 'work'), 'k') == ['co_0123abcd']
        assert (restored / 'work/k/.checkout/co_0123abcd/patches.json').read_bytes() == b'{"patches": []}'


def test_a_file_deleted_between_the_walk_and_the_selection_is_not_saved(tmp_path, monkeypatch):
    local = _kernel_state(tmp_path)
    (local / 'work/k').mkdir()
    (local / 'work/k/k.cu').write_bytes(b'kept')
    real = persist._walk
    monkeypatch.setattr(persist, '_walk', lambda root: [*real(root), ('work/k/gone.cu', str(local / 'work/k/gone.cu'))])
    restored = _save_and_restore(local, tmp_path)
    assert (restored / 'work/k/k.cu').read_bytes() == b'kept'
    assert not (restored / 'work/k/gone.cu').exists()


def test_the_walk_and_classify_agree(tmp_path):
    local = _kernel_state(tmp_path)
    rng = random.Random(7)
    pieces = ['k', 'tree', 'plans', 'x.plans', '.inputs', '.ktime_memo', '.calllog', '.op.3', '.stages',
              'runs', '.hidden', 'sub', '.checkout', 'drafts', 'projects', '.building-q', 'launches',
              'inlinesass', '.proof', '.planstage', '.erase-ab', '.erase-' + '0' * 32, '__pycache__',
              'plan_headers', 'tutorials_prior', 'a.tmp']
    files = ['f.cu', 'f.lock', 'f.trace.json', 'f.eval.lock', 'made_up.json.lock', 'p.json.lock', '.lock',
             '.proj.ab12cd_9.tmp', '.f.cu.0123456789ab.tmp', 'a.tmp', 'patches.json', 'z-wal']
    made = set()
    for _ in range(1500):
        relative = '/'.join([rng.choice(['data', 'work'])] + [rng.choice(pieces) for _ in range(rng.randint(1, 5))]
                            + [rng.choice(files)])
        path = local / relative
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b'x')
        except (IsADirectoryError, NotADirectoryError, FileExistsError):
            continue
        made.add(relative)
    walked = {relative for relative, _ in persist._walk(str(local))}
    assert walked & made == {relative for relative in made if persist.classify(relative) != 'skip'}


def test_every_atomic_writers_temp_name_is_scratch_in_an_authored_tree(tmp_path, monkeypatch):
    from rsi_core import io as rsi_io
    from lineinfo_split.nofollow import atomic_output
    local = _kernel_state(tmp_path)
    (local / 'work/k/plans').mkdir(parents=True)
    temps = []
    real = os.replace

    def replace(source, destination, **dir_fds):
        temps.append(os.path.relpath(source, local).replace(os.sep, '/'))
        return real(source, destination, **dir_fds)
    monkeypatch.setattr(os, 'replace', replace)
    rsi_io.atomic_write_json(str(local / 'data/drafts/k/dr_0123456789abcdef0123.json'), {'a': 1}, mkdir=True)
    with atomic_output(str(local / 'work/k/plans/main.toml')) as out:
        out.write('[args]\n')
    status, saved = op_handler('project_save')(SimpleNamespace(data_dir=str(local / 'data')), {
        'id': 'demo', 'project': {'schema': 'lineinfo-split/project@1', 'name': 'GEMM',
                                  'source': '__global__ void k() {}'}})
    assert status == 200 and saved['ok'], saved
    assert len(temps) >= 3 and {t.split('/')[1] for t in temps} >= {'drafts', 'k', 'projects'}, temps
    assert [t for t in temps if persist.classify(t) != 'skip'] == []


def test_a_dropped_draft_leaves_no_saved_temp_copy(tmp_path, monkeypatch):
    from rsi_core import io as rsi_io
    local = _kernel_state(tmp_path)
    draft = local / 'data/drafts/k/dr_0123456789abcdef0123.json'
    rsi_io.atomic_write_json(str(draft), {'files': {'k.cu': 'old draft'}}, mkdir=True)
    real, snapshots = os.replace, []

    def replace(source, destination, **dir_fds):
        if str(destination) == str(draft):
            snapshots.append(_save_and_restore(local, tmp_path / 'mid-write'))
        return real(source, destination, **dir_fds)
    monkeypatch.setattr(os, 'replace', replace)
    rsi_io.atomic_write_json(str(draft), {'files': {'k.cu': 'private draft'}})
    monkeypatch.setattr(os, 'replace', real)
    [restored] = snapshots
    assert [p.name for p in (restored / 'data/drafts/k').iterdir()] == [draft.name]
    (restored / 'data/drafts/k' / draft.name).unlink()
    after = _save_and_restore(restored, tmp_path / 'after-drop')
    assert not any(b'private draft' in p.read_bytes() for p in after.rglob('*') if p.is_file())


@pytest.mark.parametrize("relative", ["work/k/plans/__pycache__", "work/k/plans/.planstage", "work/k/.cache",
                                      "data/drafts/.erase-0123456789abcdef0123456789abcdef"])
def test_a_symlinked_directory_follows_the_directory_rule(tmp_path, relative):
    local = _kernel_state(tmp_path)
    target = tmp_path / 'elsewhere'
    target.mkdir()
    (target / 'contents.bin').write_bytes(b'derived cache')
    link = local / relative
    link.parent.mkdir(parents=True, exist_ok=True)
    link.symlink_to(target, target_is_directory=True)
    assert persist.skipped_dir(relative) and persist.classify(relative, directory=True) == 'skip'
    assert relative not in {rel for rel, _ in persist._walk(str(local))}


@pytest.mark.parametrize("gone,kind,mode", [("work/k/gone.h5", "history", "full"),
                                            ("work/k/sweeps/sw_0123456789abcdef.json", "sweep", "essentials")])
def test_a_history_file_or_a_sweep_deleted_after_the_selection_does_not_fail_the_save(tmp_path, monkeypatch, gone,
                                                                                      kind, mode):
    local = _kernel_state(tmp_path)
    victim = local / gone
    victim.parent.mkdir(parents=True)
    (local / 'work/k/k.cu').write_bytes(b'kept')
    victim.write_bytes(b'deleted mid-save')
    assert persist.classify(gone) == kind and gone in persist.select(str(local), mode, 16 << 20)['keep']
    args = str(local), str(tmp_path / 'volume'), mode, 16 << 20
    real = persist.select

    def select_then_delete(*args, **kwargs):
        out = real(*args, **kwargs)
        victim.unlink(missing_ok=True)
        return out
    monkeypatch.setattr(persist, 'select', select_then_delete)
    report = persist.mirror(*args)
    assert report['changed'] and not report['failed'], report
    persist.restore(args[1], str(tmp_path / 'restored'))
    restored = tmp_path / 'restored'
    assert (restored / 'work/k/k.cu').read_bytes() == b'kept' and not (restored / gone).exists()
    again = persist.mirror(*args)
    assert again['changed'] and again['failed'] == 0, again


@pytest.mark.parametrize('back_as', ['work/k/moved.h5', 'work/k/gone.h5'])
def test_a_saved_history_file_that_goes_and_comes_back_during_the_copy_is_not_missing(tmp_path, monkeypatch, back_as):
    """Edited and renamed, or removed and written again, it is the file that the saved copy holds."""
    local = _kernel_state(tmp_path)
    (local / 'work/k').mkdir()
    victim = local / 'work/k/gone.h5'
    victim.write_bytes(b'saved')
    assert persist.classify('work/k/gone.h5') == persist.classify(back_as) == 'history'
    args = str(local), str(tmp_path / 'volume'), 'full', 16 << 20
    assert persist.mirror(*args)['changed']
    (local / 'work/k/k.cu').write_bytes(b'something to save')
    select, pack = persist.select, persist._pack

    def select_then_remove(*args, **kwargs):
        out = select(*args, **kwargs)
        victim.unlink(missing_ok=True)
        return out

    def back_after_the_copy(*args, **kwargs):
        (local / back_as).write_bytes(b'edited')
        os.utime(local / back_as, (time.time() + 5,) * 2)
        return pack(*args, **kwargs)
    with monkeypatch.context() as patch:
        patch.setattr(persist, 'select', select_then_remove)
        patch.setattr(persist, '_pack', back_after_the_copy)
        assert persist.mirror(*args)['source_changed']
    persist.restore(args[1], str(tmp_path / 'before'))
    assert (tmp_path / 'before/work/k/gone.h5').read_bytes() == b'saved'
    assert persist.mirror(*args)['changed'] and persist.finish_save(args[1])
    persist.restore(args[1], str(tmp_path / 'after'))
    assert (tmp_path / 'after' / back_as).read_bytes() == b'edited'


@pytest.mark.parametrize('compact', [False, True])
@pytest.mark.parametrize('when', ['during the save', 'before a save that fails'])
def test_a_renamed_file_is_never_missing_from_the_saved_copy(tmp_path, monkeypatch, when, compact):
    local = _kernel_state(tmp_path)
    old, new = local / 'work/k/old.cu', local / 'work/k/new.cu'
    old.parent.mkdir()
    old.write_bytes(b'the only copy')
    volume = tmp_path / 'volume'
    args = str(local), str(volume), 'essentials', 16 << 20
    assert persist.mirror(*args, compact=compact)['changed']
    (local / 'work/k/k.cu').write_bytes(b'something to save')
    real = persist.select

    def select_then_rename(*a, **k):
        out = real(*a, **k)
        os.rename(old, new)
        return out
    with monkeypatch.context() as patch:
        if when == 'during the save':
            patch.setattr(persist, 'select', select_then_rename)
        else:
            os.rename(old, new)
            patch.setattr(persist, '_copy_adjacent',
                          lambda vol, target: (_ for _ in ()).throw(OSError(errno.ENOSPC, 'No space left')))
        assert persist.mirror(*args, compact=compact)['failed']
    persist.restore(str(volume), str(tmp_path / 'first'))
    assert (tmp_path / 'first/work/k/old.cu').read_bytes() == b'the only copy'
    assert persist.mirror(*args, compact=compact)['changed'] and persist.finish_save(str(volume))
    persist.restore(str(volume), str(tmp_path / 'then'))
    assert (tmp_path / 'then/work/k/new.cu').read_bytes() == b'the only copy'
    assert not (tmp_path / 'then/work/k/old.cu').exists()


def test_an_older_storage_format_is_refused_and_left_as_it_is(state, tmp_path):
    local, volume = state
    old = tmp_path / 'kscope'
    (old / 'data').mkdir(parents=True)
    (old / 'data/k.json').write_text('{}')
    assert persist.mirror(str(local), str(volume), 'full', 16 << 20)['changed']
    (tmp_path / 'volume.deleting').write_text('kscope-delete-saved@1\n')      # an order that the next start would finish
    with pytest.raises(items.ItemError, match='older storage format') as refused:
        persist.restore(str(volume), str(tmp_path / 'opened'), legacy=str(old), commit=lambda: None)
    assert refused.value.code == 'legacy_volume' and not (tmp_path / 'opened').exists()
    assert (old / 'data/k.json').read_text() == '{}' and (volume / persist.MANIFEST).is_file()


@pytest.mark.parametrize("replace", [False, True], ids=["in-place", "atomic-replace"])
def test_an_authored_rewrite_with_preserved_mtime_reaches_the_saved_copy(state, tmp_path, replace):
    local, volume = state
    source = local / "work/kernel/tree/input.bin"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"first")
    assert persist.mirror(str(local), str(volume), "full", 16 << 20)["changed"]
    before = source.stat()
    if replace:
        changed = source.with_suffix(".new")
        changed.write_bytes(b"later")
        os.replace(changed, source)
    else:
        source.write_bytes(b"later")
    os.utime(source, ns=(before.st_atime_ns, before.st_mtime_ns))
    pending = persist.pending(str(local), str(volume), "full", 16 << 20)
    assert pending == {"files": 1, "bytes": 5}
    report = persist.mirror(str(local), str(volume), "full", 16 << 20)
    assert report["changed"] and not report["failed"]
    assert persist.finish_save(str(volume))
    restored = tmp_path / "restored"
    persist.restore(str(volume), str(restored))
    assert (restored / "work/kernel/tree/input.bin").read_bytes() == b"later"


def test_a_late_authored_rewrite_keeps_the_previous_complete_snapshot(state, monkeypatch):
    local, volume = state
    source = local / "work/kernel/tree/input.bin"
    source.parent.mkdir(parents=True)
    source.write_bytes(b"first")
    assert persist.mirror(str(local), str(volume), "full", 16 << 20)["changed"]
    before = (volume / persist.MANIFEST).read_bytes()
    another = source.with_name("another.bin")
    another.write_bytes(b"new")
    copy = persist._copy
    def changed_after_copy(origin, target, mtime=None):
        copy(origin, target, mtime)
        if origin == str(another):
            stamp = source.stat()
            source.write_bytes(b"later")
            os.utime(source, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    monkeypatch.setattr(persist, "_copy", changed_after_copy)
    report = persist.mirror(str(local), str(volume), "full", 16 << 20)
    assert report["failed"] and not report["changed"]
    assert (volume / persist.MANIFEST).read_bytes() == before


def test_a_normal_save_does_not_reuse_transformed_shared_bytes(tmp_path):
    local, volume, restored = [tmp_path / name for name in ('local', 'volume', 'restored')]
    data = str(local / 'data')
    items.prepare(data)
    items.ensure_work_layout(str(local / 'work'))
    items.heads.claim(data, 'k')
    items.publish(data, 'run', 'r1', {}, {'out': b'old'}, kernel='k')
    with items.heads.update(data, 'k', 'current') as head:
        head['run'] = 'r1'
    settings = local / 'data/settings.json'
    wanted = {'retention': {'targets': {'k': {'keep': 2}, 'other': {'keep': 3}}}}
    settings.write_text(json.dumps(wanted))
    assert persist.mirror(str(local), str(volume), 'full', 16 << 20)['changed']
    persist.finish_save(str(volume))
    original_stamp = persist._stamp(str(settings))
    items.publish(data, 'run', 'r2', {}, {'out': b'new'}, kernel='k')
    with items.heads.update(data, 'k', 'current') as head:
        head['run'] = 'r2'
    items.retire_kernels(data, ['k'])
    report = persist.mirror(str(local), str(volume), 'off', 16 << 20)
    assert report['removed_saved_kernels'] == ['k'] and persist.finish_save(str(volume))
    assert 'k' not in json.loads((volume / 'data/settings.json').read_text())['retention']['targets']
    assert persist._stamp(str(settings)) == original_stamp
    report = persist.mirror(str(local), str(volume), 'full', 16 << 20)
    assert report['changed'] and not report['failed']
    assert persist.finish_save(str(volume))
    persist.restore(str(volume), str(restored))
    assert json.loads((restored / 'data/settings.json').read_text()) == wanted


def test_packed_local_reads_cost_one_volume_batch_and_a_publication_check(state, monkeypatch):
    local, volume = state
    tree = local / "work/kernel/tree"
    tree.mkdir(parents=True)
    for i in range(2 * persist.BATCH + 10):
        (tree / f"k{i}.cu").write_text(f"// {i}\n")
    monkeypatch.setattr(persist, "time", SimpleNamespace(monotonic=lambda: 10, time=time.time, time_ns=time.time_ns))
    checks = []

    def owned():
        checks.append(bool(list(volume.parent.glob(volume.name + ".candidate-*/" + persist.MANIFEST))))
        return True

    report = persist.mirror(str(local), str(volume), "full", 16 << 20, compact=True, still_mine=owned)
    assert report["changed"] and not report["failed"]
    assert len(json.loads((volume / persist.MANIFEST).read_bytes())["packed"]) >= 2 * persist.BATCH
    assert checks == [False, True]


def test_slow_packed_read_rechecks_ownership_before_writing(state, monkeypatch):
    local, volume = state
    clock = [10]
    checks = []
    monkeypatch.setattr(persist, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time, time_ns=time.time_ns))
    original = persist._mirror_file

    def delayed(*args, **kwargs):
        result = original(*args, **kwargs)
        clock[0] += 1.1
        return result

    def old_owner():
        checks.append(clock[0])
        return len(checks) == 1

    monkeypatch.setattr(persist, "_mirror_file", delayed)
    monkeypatch.setattr(persist, "_pack", lambda *args: pytest.fail("wrote after losing the lease"))
    report = persist.mirror(str(local), str(volume), "full", 16 << 20,
                            compact=True, still_mine=old_owner)
    assert checks == [10, 11.1]
    assert report["lease_stop"] and not report["changed"]
    assert not list(volume.parent.glob(volume.name + ".candidate-*"))


@pytest.mark.parametrize("descriptors", [False, True])
def test_packed_restore_prepares_a_parent_once_and_restores_metadata(state, tmp_path, monkeypatch, descriptors):
    local, volume = state
    tree = local / "work/kernel/tree"
    tree.mkdir(parents=True)
    for n in range(8):
        f = tree / f"{n}.cu"
        f.write_bytes(bytes([n]) * n)
        f.chmod(0o601 + n)
        os.utime(f, ns=(1750000000000000123 + n,) * 2)
    rep = persist.mirror(str(local), str(volume), "full", 16 << 20, compact=True)
    assert rep["changed"] and not rep["failed"]
    saved = json.loads((volume / persist.MANIFEST).read_bytes())
    assert all(f"work/kernel/tree/{n}.cu" in saved["packed"] for n in range(8))
    if not descriptors:
        monkeypatch.setattr(os, "supports_fd", set())
    real_makedirs = os.makedirs
    created = []

    def remember(path, *args, **kwargs):
        created.append(Path(path))
        return real_makedirs(path, *args, **kwargs)

    monkeypatch.setattr(os, "makedirs", remember)
    for attempt in ("first", "second"):
        dest = tmp_path / attempt
        assert persist.restore(str(volume), str(dest)) == len(saved["files"])
        restored = dest / "work/kernel/tree"
        assert created.count(restored) == 1
        for n in range(8):
            path = restored / f"{n}.cu"
            assert path.read_bytes() == bytes([n]) * n
            before = (tree / path.name).stat()
            after = path.stat()
            assert (after.st_mode, after.st_mtime_ns) == (before.st_mode, before.st_mtime_ns)


def test_compact_snapshot_round_trip_for_mixed_work(state, tmp_path):
    import zipfile
    local, volume = state
    tree = local / "work/kernel/tree"
    tree.mkdir(parents=True)
    for i in range(201):
        (tree / f"kernel{i}.cu").write_text(f"// {i}\n")
    (tree / "empty").touch()
    (tree / "проба").write_text("λ")
    (tree / "kernel0.cu").chmod(0o751)
    (tree / "include").symlink_to("kernel0.cu")
    (tree / "large").write_bytes(b"x" * (persist.PACK_LEAF + 1))
    stamp = (tree / "kernel0.cu").stat().st_mtime_ns
    report = persist.mirror(str(local), str(volume), "full", 16 << 20, compact=True)
    assert report["changed"] and not report["failed"]
    saved = json.loads((volume / persist.MANIFEST).read_bytes())
    assert saved["schema"] == persist.PACK_SCHEMA
    with zipfile.ZipFile(volume / persist.PACK_PATH) as archive:
        assert archive.namelist() == saved["packed"]
        assert archive.read("work/kernel/tree/kernel0.cu") == b"// 0\n"
    assert len(saved["packed"]) > 201
    assert (volume / "work/kernel/tree/include").is_symlink()
    assert not (volume / "work/kernel/tree/kernel0.cu").exists()
    assert (volume / "work/kernel/tree/large").is_file()
    dest = tmp_path / "restored"
    assert persist.restore(str(volume), str(dest)) == len(saved["files"])
    restored = dest / "work/kernel/tree"
    assert (restored / "empty").read_bytes() == b""
    assert (restored / "проба").read_text() == "λ"
    assert (restored / "kernel0.cu").stat().st_mode & 0o777 == 0o751
    assert (restored / "kernel0.cu").stat().st_mtime_ns == stamp
    assert (restored / "include").is_symlink()
    assert (restored / "include").read_bytes() == b"// 0\n"
    assert (restored / "large").read_bytes() == (tree / "large").read_bytes()
    assert items.export_metadata(str(local / "data")) == items.export_metadata(str(dest / "data"))
    assert persist.pending(str(dest), str(volume), "full", 16 << 20)["files"] == 0
    assert not persist.mirror(str(dest), str(volume), "full", 16 << 20)["changed"]


def test_compact_save_upgrade_downgrade_and_failure(state, tmp_path, monkeypatch):
    local, volume = state
    tree = local / "work/kernel/tree"
    tree.mkdir(parents=True)
    source = tree / "first.cu"
    source.write_text("one")
    def write(compact):
        return persist.mirror(str(local), str(volume), "full", 16 << 20, compact=compact)

    assert write(False)["changed"]
    assert (volume / "work/kernel/tree/first.cu").read_text() == "one"
    source.write_text("two")
    pack = persist._pack

    def edit_after_pack(*args):
        pack(*args)
        source.write_text("three")

    with monkeypatch.context() as patch:
        patch.setattr(persist, "_pack", edit_after_pack)
        attempt = write(True)
        assert attempt["failed"] and attempt["source_changed"]
        assert (volume / "work/kernel/tree/first.cu").read_text() == "one"
    assert write(True)["changed"]
    assert (volume / persist.PACK_PATH).is_file()
    assert persist.finish_save(str(volume))
    source.write_text("four")
    assert write(False)["changed"]
    assert persist.finish_save(str(volume))
    assert not (volume / persist.PACK_PATH).exists()
    assert (volume / "work/kernel/tree/first.cu").read_text() == "four"


@pytest.mark.parametrize("part", ["body", "list", "sizes"])
def test_incomplete_compact_snapshot_refuses_to_open(state, tmp_path, part):
    local, volume = state
    assert persist.mirror(str(local), str(volume), "full", 16 << 20, compact=True)["changed"]
    path = volume / persist.MANIFEST
    saved = json.loads(path.read_bytes())
    if part == "body":
        archive = volume / persist.PACK_PATH
        archive.write_bytes(archive.read_bytes()[:-1])
    elif part == "list":
        saved["packed"].pop()
    else:
        saved["files"][saved["packed"][0]][0] += 1
    path.write_text(json.dumps(saved))
    with pytest.raises(items.ItemError) as exc:
        persist.restore(str(volume), str(tmp_path / "restore"))
    assert exc.value.code == "snapshot_archive"


def test_compact_carry_preserves_survivors_and_redacts_settings(state, tmp_path):
    local, volume = state
    data = str(local / "data")
    heads.claim(data, "kept")
    items.publish(data, "run", "r2", {}, {"result": b"live"}, kernel="kept")
    settings = local / "data/settings.json"
    settings.write_text(json.dumps({"retention": {"targets": {
        "kernel": {"keep": 2}, "kept": {"keep": 3}}}}))
    assert persist.mirror(str(local), str(volume), "full", 16 << 20, compact=True)["changed"]
    items.retire_kernels(data, ["kernel"])
    report = persist.mirror(str(local), str(volume), "off", 16 << 20)
    assert report["removed_saved_kernels"] == ["kernel"]
    assert persist.finish_save(str(volume))
    dest = tmp_path / "restore"
    persist.restore(str(volume), str(dest))
    assert json.loads((dest / "data/settings.json").read_bytes())["retention"]["targets"] == {"kept": {"keep": 3}}
    assert Path(items.path(str(dest / "data"), "run", "r2", "result")).read_bytes() == b"live"
    assert not any(p.name == "data.bin" for p in dest.rglob("*"))


@pytest.mark.parametrize('compact', [False, True])
def test_restore_gets_the_restart_time_from_one_manifest(state, tmp_path, monkeypatch, compact):
    local, volume = state
    report = persist.mirror(str(local), str(volume), 'full', 16 << 20, compact=compact)
    assert report['changed'] and report['failed'] == 0
    newest = persist.newest_mtime(str(volume))
    calls = []
    read = persist._read_manifest

    def once(path):
        calls.append(path)
        return read(path)

    monkeypatch.setattr(persist, '_read_manifest', once)
    details = {}
    n = persist.restore(str(volume), str(tmp_path / 'restore'), report=details,
                        legacy=str(tmp_path / 'empty-legacy'))
    assert n > 0
    assert calls == [str(volume)]
    assert details['newest_mtime'] == newest
    assert details['packed_files'] == (n if compact else 0)
    for stage in ("restore_checks_s", "manifest_s", "manifest_read_s", "prepare_store_s", "path_check_s",
                  "unpack_s", "copy_files_s", "metadata_s"):
        assert details[stage] >= 0
    if compact:
        assert details['archive_bytes'] == (volume / persist.PACK_PATH).stat().st_size
        for stage in ("archive_read_s", "archive_wait_s", "archive_verify_s", "archive_decode_s"):
            assert details[stage] >= 0
    else:
        assert not any(name.startswith("archive_") for name in details)


@pytest.mark.parametrize('workers', [1, 4])
def test_only_the_archive_read_overlaps_local_store_setup(state, tmp_path, monkeypatch, workers):
    from threading import Event, get_ident

    local, volume = state
    assert persist.mirror(str(local), str(volume), 'full', 16 << 20, compact=True)['changed']
    caller = get_ident()
    reading, preparing = Event(), Event()
    read, prepare = persist._read_archive, items.prepare

    def overlap(root):
        assert (get_ident() != caller) == (workers > 1)
        assert not reading.is_set()
        reading.set()
        assert preparing.wait(5)
        return read(root)

    def setup(data):
        assert get_ident() == caller
        if workers > 1:
            assert reading.wait(5)
        else:
            assert not reading.is_set()
        preparing.set()
        return prepare(data)

    monkeypatch.setattr(persist, '_read_archive', overlap)
    monkeypatch.setattr(items, 'prepare', setup)
    dest = tmp_path / 'restored'
    assert persist.restore(str(volume), str(dest), workers=workers) > 0
    assert reading.is_set() and preparing.is_set()
    assert Path(items.path(str(dest / 'data'), 'run', 'r1', 'data.bin')).read_bytes() == b'private'


def test_an_archive_changed_after_read_and_before_setup_finishes_is_refused(state, tmp_path, monkeypatch):
    from threading import Event

    local, volume = state
    assert persist.mirror(str(local), str(volume), 'full', 16 << 20, compact=True)['changed']
    done = Event()
    read, prepare = persist._read_archive, items.prepare

    def read_before_change(root):
        result = read(root)
        done.set()
        return result

    def setup(data):
        prepare(data)
        assert done.wait(5)
        with (volume / persist.PACK_PATH).open('ab') as changed:
            changed.write(b'!')

    monkeypatch.setattr(persist, '_read_archive', read_before_change)
    monkeypatch.setattr(items, 'prepare', setup)
    monkeypatch.setattr(persist, '_restore_small', lambda *a, **k: pytest.fail("unexpected write"))
    with pytest.raises(items.ItemError) as error:
        persist.restore(str(volume), str(tmp_path / 'restored'))
    assert error.value.code == 'snapshot_changed'


@pytest.mark.parametrize('bad_path', [False, True])
def test_archive_read_errors_wait_for_all_path_checks(state, tmp_path, bad_path):
    local, volume = state
    assert persist.mirror(str(local), str(volume), 'full', 16 << 20, compact=True)['changed']
    if bad_path:
        path = volume / persist.MANIFEST
        manifest = json.loads(path.read_bytes())
        manifest['files']['work/../other'] = [0, 0]
        path.write_text(json.dumps(manifest))
    (volume / persist.PACK_PATH).unlink()
    with pytest.raises(items.ItemError) as error:
        persist.restore(str(volume), str(tmp_path / 'restored'))
    assert error.value.code == ('snapshot_path' if bad_path else 'snapshot_archive')


def test_native_restore_does_not_scan_an_absent_legacy_tree(state, tmp_path, monkeypatch):
    local, volume = state
    saved = persist.mirror(str(local), str(volume), "full", 16 << 20, compact=True)
    assert saved["changed"] and not saved["failed"]
    absent = tmp_path / "old-workspace"
    old_walk = os.walk
    seen = []

    def track(path, *a, **kw):
        if absent in Path(path).parents:
            seen.append(path)
        return old_walk(path, *a, **kw)

    monkeypatch.setattr(os, "walk", track)
    assert persist.restore(str(volume), str(tmp_path / "new"), legacy=str(absent)) > 0
    assert not seen


def test_a_missing_current_copy_is_restored_from_previous(state, tmp_path):
    local, volume = state
    saved = persist.mirror(str(local), str(volume), "full", 16 << 20, compact=True)
    assert saved["changed"] and not saved["failed"]
    previous = Path(str(volume) + ".previous")
    volume.rename(previous)
    restored = tmp_path / "new"
    assert persist.restore(str(volume), str(restored)) > 0
    assert not previous.exists()
    assert items.export_metadata(str(restored / "data")) == items.export_metadata(str(local / "data"))


@pytest.mark.parametrize("compact", [False, True])
@pytest.mark.parametrize("damage", ["newer format", "cut record", "no record"])
def test_a_saved_copy_this_release_cannot_read_is_refused_and_left_as_it_is(state, tmp_path, damage, compact):
    local, volume = state
    args = str(local), str(volume), "full", 16 << 20
    assert persist.mirror(*args, compact=compact)["changed"]
    record = volume / persist.MANIFEST
    if damage == "newer format":
        record.write_text(json.dumps(dict(json.loads(record.read_bytes()), schema="kscope-mirror@3")))
    elif damage == "cut record":
        record.write_bytes(record.read_bytes()[:-1])
    else:
        record.unlink()
    before = {str(p): p.read_bytes() for p in volume.rglob("*") if p.is_file()}
    (local / "work/new.cu").write_text("a newer edit")
    for attempt in (lambda: persist.restore(str(volume), str(tmp_path / "restored"), commit=lambda: None),
                    lambda: persist.mirror(*args), lambda: persist.mirror(*args, compact=True)):
        with pytest.raises(items.ItemError):
            attempt()
    assert {str(p): p.read_bytes() for p in volume.rglob("*") if p.is_file()} == before
    assert not list(tmp_path.glob("volume.*"))


@pytest.mark.parametrize("compact", [False, True])
def test_a_new_archive_is_read_back_before_the_copy_before_it_retires(state, monkeypatch, compact):
    local, volume = state
    args = str(local), str(volume), "full", 16 << 20
    assert persist.mirror(*args, compact=compact)["changed"]
    before = {str(p): p.read_bytes() for p in volume.rglob("*") if p.is_file()}
    (local / "work/new.cu").write_text("a newer edit")

    class CutOff(io.BufferedWriter):
        def write(self, data):
            return super().write(bytes(data)[:-1])

    def short(path, mode="r", *rest, **options):
        return CutOff(io.FileIO(path, "x")) if mode == "xb" else open(path, mode, *rest, **options)

    with monkeypatch.context() as patch:
        patch.setattr(persist, "open", short, raising=False)
        report = persist.mirror(*args, compact=True)
    assert report["failed"] and not report["changed"]
    assert {str(p): p.read_bytes() for p in volume.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("damage", ["cut archive", "cut file", "missing file", "no record"])
def test_a_damaged_new_copy_keeps_the_copy_before_it(state, tmp_path, damage):
    """A container that died between the switch to a new copy and the end of the one before."""
    local, volume = state
    args = str(local), str(volume), "full", 16 << 20
    large = local / "work/large.cu"
    large.parent.mkdir(exist_ok=True)
    large.write_bytes(b"// " + bytes(persist.PACK_LEAF))
    assert persist.mirror(*args, compact=False)["changed"]
    (local / "work/new.cu").write_text("a newer edit")
    assert persist.mirror(*args, compact=True)["changed"]
    previous = Path(str(volume) + ".previous")
    before = {str(p): p.read_bytes() for p in previous.rglob("*") if p.is_file()}
    damaged = volume / {"cut archive": persist.PACK_PATH, "no record": persist.MANIFEST}.get(damage, "work/large.cu")
    whole = damaged.read_bytes()
    damaged.unlink()                                 # large.cu may be a link to the older copy's file
    if damage.startswith("cut"):
        damaged.write_bytes(whole[:-1])
    with pytest.raises(items.ItemError) as refused:
        persist.restore(str(volume), str(tmp_path / "restored"), commit=lambda: None)
    assert refused.value.code == {"cut archive": "snapshot_archive", "no record": "snapshot_manifest"}.get(
        damage, "snapshot_file")
    assert {str(p): p.read_bytes() for p in previous.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("damage", ["cut", "missing"])
def test_a_saved_file_that_is_not_whole_is_refused(state, tmp_path, damage):
    local, volume = state
    (local / "work/new.cu").write_text("somebody's kernel")
    assert persist.mirror(str(local), str(volume), "full", 16 << 20)["changed"]
    saved = volume / "work/new.cu"
    saved.write_text("somebody's") if damage == "cut" else saved.unlink()
    with pytest.raises(items.ItemError) as refused:
        persist.restore(str(volume), str(tmp_path / "restored"))
    assert refused.value.code == "snapshot_file"


def test_a_switch_that_fails_both_ways_never_deletes_the_only_copy(state, tmp_path, monkeypatch):
    local, volume = state
    args = str(local), str(volume), "full", 16 << 20
    assert persist.mirror(*args)["changed"]
    before = {p.relative_to(volume).as_posix(): p.read_bytes() for p in volume.rglob("*") if p.is_file()}
    (local / "work/new.cu").write_text("a newer edit")
    rename, calls = os.rename, []

    def failing(source, target):
        if str(target) == str(volume):
            calls.append(source)
            raise OSError("the Volume refused the rename")
        return rename(source, target)

    with monkeypatch.context() as patch:
        patch.setattr(os, "rename", failing)
        report = persist.mirror(*args)
    assert report["failed"] and not report["changed"]
    assert len(calls) >= 2                           # the new copy, then the one before
    previous = Path(str(volume) + ".previous")
    with pytest.raises(items.ItemError):
        persist.finish_save(str(volume))
    assert {p.relative_to(previous).as_posix(): p.read_bytes() for p in previous.rglob("*") if p.is_file()} == before
    assert persist.mirror(*args)["changed"]          # the next save puts it back first, then replaces it
    assert persist.finish_save(str(volume)) and not previous.exists()
    persist.restore(str(volume), str(tmp_path / "restored"))
    assert (tmp_path / "restored/work/new.cu").read_text() == "a newer edit"


def _saved_twice(state):
    """A first saved copy, and a newer one switched in whose retirement of the first is still due."""
    local, volume = state
    args = str(local), str(volume), "full", 16 << 20
    (local / "work/edit.cu").write_text("first")
    assert persist.mirror(*args)["changed"]
    (local / "work/edit.cu").write_text("second")
    assert persist.mirror(*args)["changed"]
    return args, Path(str(volume) + ".previous")


@pytest.mark.parametrize("damage", ["cut off", "missing", "bad path"])
def test_no_caller_can_retire_the_copy_before_a_newer_one_that_is_not_whole(state, damage):
    _args, previous = _saved_twice(state)
    volume = state[1]
    if damage == "cut off":
        (volume / "work/edit.cu").write_text("s")
    elif damage == "missing":
        (volume / "work/edit.cu").unlink()
    else:
        manifest = json.loads((volume / persist.MANIFEST).read_text())
        manifest["files"]["work/../../outside"] = [0, 0]
        (volume / persist.MANIFEST).write_text(json.dumps(manifest))
    with pytest.raises(items.ItemError):
        persist.finish_save(str(volume))
    assert (previous / "work/edit.cu").read_text() == "first"


@pytest.mark.parametrize("compact", [False, True])
def test_newer_edits_are_saved_over_a_copy_whose_commit_failed(state, tmp_path, monkeypatch, compact):
    """The last confirmed copy stays beside them all, and takes over again if a switch stops halfway."""
    _args, previous = _saved_twice(state)
    local, volume = state
    args = str(local), str(volume), "full", 16 << 20
    (local / "work/edit.cu").write_text("third")
    assert persist.mirror(*args, compact=compact)["changed"]
    assert (previous / "work/edit.cu").read_text() == "first"
    persist.restore(str(volume), str(tmp_path / "third"), commit=lambda: None)
    assert (tmp_path / "third/work/edit.cu").read_text() == "third" and not previous.exists()
    (local / "work/edit.cu").write_text("fourth")
    assert persist.mirror(*args, compact=compact)["changed"]
    (local / "work/edit.cu").write_text("fifth")
    rename = os.rename

    def killed(source, target):
        if str(target) == str(volume):
            raise KeyboardInterrupt
        return rename(source, target)
    with monkeypatch.context() as patch:
        patch.setattr(persist.os, "rename", killed)
        with pytest.raises(KeyboardInterrupt):
            persist.mirror(*args, compact=compact)
    assert not volume.exists()
    persist.restore(str(volume), str(tmp_path / "confirmed"), commit=lambda: None)
    assert (tmp_path / "confirmed/work/edit.cu").read_text() == "third"


@pytest.mark.parametrize("whole", [True, False])
@pytest.mark.parametrize("mode", ["full", "off"])
@pytest.mark.parametrize("overtaken", [False, True])
def test_a_stop_during_the_switch_goes_back_to_the_newest_proven_copy(state, tmp_path, monkeypatch, mode, whole,
                                                                      overtaken):
    """The second copy's commit succeeded, as after an exit's first save, and nobody removed the first one yet.
    Only a second copy that isn't whole leaves the first one as the last proven copy."""
    args, _previous = _saved_twice(state)
    local, volume = state
    if not whole:
        (volume / "work/edit.cu").write_text("s")
    (local / "work/edit.cu").write_text("third")
    items.remove(str(local / "data"), [("run", "r1")])
    rename, copy, edits = os.rename, persist._copy, []

    def killed(source, target):
        if str(target) == str(volume):
            raise KeyboardInterrupt
        return rename(source, target)

    def edited(src, target, mtime=None):
        copy(src, target, mtime)
        if overtaken and src == str(local / "work/edit.cu") and not edits:
            edits.append((local / "work/edit.cu").write_text("the fourth"))
    with monkeypatch.context() as patch:
        patch.setattr(persist.os, "rename", killed)
        patch.setattr(persist, "_copy", edited)
        with pytest.raises(KeyboardInterrupt):
            persist.mirror(args[0], args[1], mode, args[3], confirmed=True, rounds=persist.ROUNDS)
    assert not volume.exists()
    persist.restore(str(volume), str(tmp_path / "restored"), commit=lambda: None)
    assert (tmp_path / "restored/work/edit.cu").read_text() == ("second" if whole else "first")


def _while_listed(monkeypatch, path, move, noted=True):
    """``move()`` the file at ``path`` when the next save's selection comes to it, so that it is listed under neither
    name. The first walk of a save only notes which files are there, and ``noted=False`` hides the file from that one
    too."""
    walk, walks = persist._walk, []

    def moving(root):
        walks.append(1)
        first, second = len(walks) == 1, len(walks) == 2
        for rel, source in list(walk(root)):
            if second and source == str(path):
                move()
            elif not (first and not noted and source == str(path)):
                yield rel, source
    monkeypatch.setattr(persist, "_walk", moving)


@pytest.mark.parametrize("mode,name", [("essentials", "moved.cu"), ("full", "moved.cu"), ("full", "table.csv")])
def test_a_file_moved_while_the_folders_are_listed_is_not_missing(state, monkeypatch, mode, name):
    """It moves from a folder that wasn't listed yet into one that was, so the listing has neither name."""
    local, volume = state
    old, new = local / "work/kernel/z" / name, local / "work/kernel/a" / name
    old.parent.mkdir(parents=True)
    new.parent.mkdir()
    old.write_text("made by a person")
    os.utime(old, (1.7e9, 1.7e9))
    _while_listed(monkeypatch, old, lambda: os.rename(old, new))
    args = str(local), str(volume), mode, 16 << 20
    report = persist.mirror(*args)
    assert new.exists() and report["source_changed"] and not report["changed"]
    assert persist.mirror(*args)["changed"]
    assert (volume / "work/kernel/a" / name).read_text() == "made by a person"


@pytest.mark.parametrize("moved_before", [False, True])
def test_a_file_edited_and_moved_while_the_folders_are_listed_is_not_missing(state, monkeypatch, moved_before):
    """Its new name has a new time, like any new file, but the save knows that the old one was there. The saved copy may
    know it under yet another name."""
    local, volume = state
    old, new = local / "work/kernel/z/source.cu", local / "work/kernel/a/source.cu"
    saved = local / "work/kernel/saved/source.cu" if moved_before else old
    for folder in {old.parent, saved.parent}:
        folder.mkdir(parents=True)
    new.parent.mkdir()
    saved.write_text("saved")
    args = str(local), str(volume), "essentials", 16 << 20
    assert persist.mirror(*args)["changed"]
    os.rename(saved, old)

    def move():
        old.write_text("edited")
        os.utime(old, (time.time() + 5,) * 2)
        os.rename(old, new)
    _while_listed(monkeypatch, old, move)
    assert persist.mirror(*args)["source_changed"] and new.exists()
    assert (volume / saved.relative_to(local)).read_text() == "saved"
    assert persist.mirror(*args)["changed"] and (volume / "work/kernel/a/source.cu").read_text() == "edited"


@pytest.mark.parametrize("noted", [True, False])
def test_a_file_written_again_while_the_folders_are_listed_is_not_missing(state, monkeypatch, noted):
    """KernelScope removes each posted file whose text changed and writes it again at the same path. When the save first
    looks in that moment too, only the saved copy knows the file."""
    local, volume = state
    path = local / "work/kernel/tree/source.cu"
    path.parent.mkdir(parents=True)
    path.write_text("saved")
    args = str(local), str(volume), "essentials", 16 << 20
    assert persist.mirror(*args)["changed"]
    (local / "work/kernel/other.cu").write_text("something to save")

    def write_again():
        path.unlink()
        path.write_text("edited")
        os.utime(path, (time.time() + 5,) * 2)
    _while_listed(monkeypatch, path, write_again, noted)
    assert persist.mirror(*args)["source_changed"]
    assert (volume / "work/kernel/tree/source.cu").read_text() == "saved"
    assert persist.mirror(*args)["changed"]
    assert (volume / "work/kernel/tree/source.cu").read_text() == "edited"


def test_a_file_deleted_before_a_save_does_not_let_new_files_cancel_it(state, monkeypatch):
    """Only a file that goes during the save may be the new one under its old name."""
    local, volume = state
    folder = local / "work/kernel"
    folder.mkdir(parents=True)
    (folder / "old.cu").write_text("deleted later")
    args = str(local), str(volume), "essentials", 16 << 20
    assert persist.mirror(*args)["changed"]
    (folder / "old.cu").unlink()
    (folder / "edit.cu").write_text("the edit")
    copy = persist._copy

    def while_a_job_writes(src, target, mtime=None):
        copy(src, target, mtime)
        if src == str(folder / "edit.cu"):
            (folder / "new.cu").write_text("written meanwhile")
    monkeypatch.setattr(persist, "_copy", while_a_job_writes)
    assert persist.mirror(*args)["changed"] and (folder / "new.cu").exists()
    assert (volume / "work/kernel/edit.cu").read_text() == "the edit"
    assert not (volume / "work/kernel/old.cu").exists()


def test_a_failed_read_never_drops_the_newest_committed_copy(state, monkeypatch):
    """Taken for "not whole", the copy would have given up its name although its commit had worked."""
    args, previous = _saved_twice(state)
    local, volume = state
    (local / "work/edit.cu").write_text("third")

    def unreadable(vol):
        raise OSError(errno.EIO, "Input/output error")
    with monkeypatch.context() as patch:
        patch.setattr(persist, "_check_promoted", unreadable)
        report = persist.mirror(*args, confirmed=True)
    assert report["failed"] and not report["changed"]
    assert (volume / "work/edit.cu").read_text() == "second" and (previous / "work/edit.cu").read_text() == "first"
    assert persist.mirror(*args, confirmed=True)["changed"]
    assert (volume / "work/edit.cu").read_text() == "third" and (previous / "work/edit.cu").read_text() == "second"


def test_only_the_leases_holder_puts_an_interrupted_switch_back(state, tmp_path):
    _args, previous = _saved_twice(state)
    volume = state[1]
    assert persist.finish_save(str(volume))
    os.rename(volume, previous)
    with pytest.raises(items.ItemError, match="Another container"):
        persist.restore(str(volume), str(tmp_path / "back"), commit=lambda: None, still_mine=lambda: False)
    assert previous.is_dir() and not volume.exists()


def test_an_item_stored_again_keeps_what_its_saved_form_owned(state):
    """A run filed again under its id loses its notes here. Nobody deleted them, and the new run isn't saved."""
    local, volume = state
    data = str(local / "data")
    for note in ("kept", "deleted"):
        items.publish(data, "runnote", note, {"run_id": "r1"}, kernel="kernel", owner=("run", "r1"))
    assert persist.mirror(str(local), str(volume), "full", 16 << 20)["changed"]
    items.publish(data, "run", "r1", {}, {"data.bin": b"again"}, kernel="kernel", replace=True)
    assert not persist.mirror(str(local), str(volume), "off", 16 << 20)["changed"]
    items.remove(data, [("run", "r1")])
    assert persist.mirror(str(local), str(volume), "off", 16 << 20)["changed"]
    assert json.loads((volume / persist.MANIFEST).read_text())["metadata"]["items"] == []


@pytest.mark.parametrize("fault", ["a cut payload", "saved settings that don't parse"])
def test_a_deleted_kernel_leaves_the_saved_copy_though_another_file_is_broken(state, fault):
    local, volume = state
    data = str(local / "data")
    heads.claim(data, "private")
    (local / "work/private").mkdir()
    (local / "work/private/private.cu").write_text("private")
    (local / "data/settings.json").write_text("{" if "settings" in fault else "{}")
    assert persist.mirror(str(local), str(volume), "full", 16 << 20)["changed"]
    if "payload" in fault:
        os.chmod(items.path(data, "run", "r1", "data.bin"), 0o600)
        Path(items.path(data, "run", "r1", "data.bin")).write_bytes(b"p")
    items.retire_kernels(data, ["private"], paths=[str(local / "work/private")])
    report = persist.mirror(str(local), str(volume), "full" if "payload" in fault else "off", 16 << 20)
    assert report["changed"] and report["removed_saved_kernels"] == ["private"]
    assert bool(report["failed"]) == ("payload" in fault)
    assert not (volume / "work/private/private.cu").exists()
    assert Path(items.path(data, "run", "r1", "data.bin").replace(str(local), str(volume))).read_bytes() == b"private"


@pytest.mark.parametrize("compact", [False, True])
def test_a_save_goes_over_only_what_changed_while_it_copied(state, tmp_path, monkeypatch, compact):
    """Every file is edited once during the first copy. Starting over each time would never end."""
    local, volume = state
    tree = local / "work/kernel/tree"
    tree.mkdir(parents=True)
    files = [tree / f"{n}.cu" for n in range(12)]
    for f in files:
        f.write_text("old")
    (tree / "gone.cu").write_text("goes meanwhile")
    args = str(local), str(volume), "full", 16 << 20
    assert persist.mirror(*args)["changed"]
    for f in files:
        f.write_text("mid")
    real, seen = persist._mirror_file, []

    def editing(rel, **kw):
        out = real(rel, **kw)
        if rel.endswith(".cu") and rel not in seen[:13] and len(seen) < 13:
            (local / rel).write_text("new " + rel) if "gone" not in rel else (local / rel).unlink()
        seen.append(rel)
        return out
    monkeypatch.setattr(persist, "_mirror_file", editing)
    report = persist.mirror(*args, compact=compact, rounds=persist.ROUNDS)
    assert report["changed"] and not report["failed"] and report["source_retries"] <= 2, report
    again = [rel for rel in seen if seen.count(rel) > 1]
    assert again and all(rel.endswith(".cu") for rel in again), "only edited files are copied twice"
    assert (Path(str(volume) + ".previous") / "work/kernel/tree/0.cu").read_text() == "old"
    assert persist.finish_save(str(volume))
    persist.restore(str(volume), str(tmp_path / "back"))
    assert {p.name: p.read_text() for p in (tmp_path / "back/work/kernel/tree").iterdir()} == {
        p.name: p.read_text() for p in tree.iterdir()}
    assert not list(volume.parent.glob(volume.name + ".candidate-*"))


def test_an_edit_in_place_never_reaches_the_kept_copy_through_a_link(state, monkeypatch):
    """An unchanged file is linked into the new copy, and then it changes."""
    local, volume = state
    source = local / "work/kernel/tree/linked.cu"
    source.parent.mkdir(parents=True)
    source.write_text("old")
    args = str(local), str(volume), "full", 16 << 20
    assert persist.mirror(*args)["changed"]
    (local / "work/kernel/tree/other.cu").write_text("an edit")
    write, tries = persist._write_records, []

    def edited(*a):
        write(*a)
        if not tries:
            source.write_text("new")
        tries.append(1)
    monkeypatch.setattr(persist, "_write_records", edited)
    assert persist.mirror(*args, rounds=persist.ROUNDS)["source_retries"] == 1
    assert (volume / "work/kernel/tree/linked.cu").read_text() == "new"
    assert (Path(str(volume) + ".previous") / "work/kernel/tree/linked.cu").read_text() == "old"


@pytest.mark.parametrize("hold_s", [60, -1])
def test_the_last_round_holds_the_writers_so_steady_work_cannot_starve_a_save(state, monkeypatch, hold_s):
    """Somebody writes to the store in every round. A round that took long is never repeated with writers waiting."""
    import threading
    local, volume = state
    data = str(local / "data")
    persist.mirror(str(local), str(volume), "full", 16 << 20)
    (local / "work/edit.cu").write_text("edit")
    monkeypatch.setattr(persist, "HOLD_S", hold_s)
    write, threads = persist._write_records, []

    def busy(*a):
        write(*a)
        thread = threading.Thread(target=heads.claim, args=(data, f"busy{len(threads)}"))
        threads.append(thread)
        thread.start()
        thread.join(1)
    monkeypatch.setattr(persist, "_write_records", busy)
    report = persist.mirror(str(local), str(volume), "full", 16 << 20, rounds=persist.ROUNDS)
    for thread in threads:
        thread.join(30)
        assert not thread.is_alive()
    if hold_s < 0:
        assert report["source_changed"] and not report["changed"] and len(threads) == persist.ROUNDS - 1
        return
    assert report["changed"] and not report["failed"] and len(threads) == persist.ROUNDS, report
    kernels = json.loads((volume / persist.MANIFEST).read_text())["metadata"]["kernels"]
    assert "busy2" in kernels and "busy3" not in kernels
    assert "busy3" in items.export_metadata(data)["kernels"], "the edit that waited is there afterwards"


def test_no_further_round_when_the_caller_says_so(state, monkeypatch):
    local, volume = state
    asked, write = [], persist._write_records

    def edited(*a):
        write(*a)
        heads.claim(str(local / "data"), f"k{len(asked)}")
    monkeypatch.setattr(persist, "_write_records", edited)
    report = persist.mirror(str(local), str(volume), "full", 16 << 20, rounds=persist.ROUNDS,
                            settle=lambda: asked.append(1))
    assert asked == [1] and report["source_changed"] and not volume.exists()


@pytest.mark.parametrize("mode", ["full", "off"])
def test_a_copy_that_took_over_is_committed_though_the_store_then_failed(state, monkeypatch, mode):
    """The files match on the next try, so a report without the change would call uncommitted work saved."""
    local, volume = state
    args = str(local), str(volume), mode, 16 << 20
    assert persist.mirror(*args[:2], "full", args[3])["changed"]
    (local / "work/edit.cu").write_text("edit")
    items.remove(str(local / "data"), [("run", "r1")])
    writing = items.writing

    @contextlib.contextmanager
    def failing(*a, **k):
        with writing(*a, **k) as db:
            yield db
        raise OSError(5, "Input/output error")
    monkeypatch.setattr(items, "writing", failing)
    report = persist.mirror(*args)
    assert report["changed"] and not report["failed"]
    assert json.loads((volume / persist.MANIFEST).read_text())["metadata"]["items"] == []


def test_files_of_a_deleted_kernel_that_still_wait_for_their_erasure_are_not_saved(state):
    """Restored without the kernel's record, they would bring the kernel back."""
    local, volume = state
    data, folder = str(local / "data"), local / "work/private"
    heads.claim(data, "private")
    folder.mkdir()
    (folder / "private.cu").write_text("private")
    (local / "work/private_too").mkdir()
    (local / "work/private_too/kept.cu").write_text("another kernel's")
    args = str(local), str(volume), "full", 16 << 20
    assert persist.mirror(*args)["changed"] and (volume / "work/private/private.cu").exists()
    items.retire_kernels(data, ["private"], paths=[str(folder)], drain=False)
    report = persist.mirror(*args)
    assert folder.exists() and report["changed"] and not report["failed"], report
    assert not (volume / "work/private/private.cu").exists()
    assert (volume / "work/private_too/kept.cu").read_text() == "another kernel's"


def test_the_failed_copy_goes_before_the_deletions_are_copied(state, monkeypatch):
    """On a full Volume the deletions need its room."""
    local, volume = state
    args = str(local), str(volume), "full", 16 << 20
    assert persist.mirror(*args)["changed"]
    (local / "work/edit.cu").write_text("too much")
    items.remove(str(local / "data"), [("run", "r1")])

    def full(*a, **k):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(persist, "_copy", full)
    carry, seen = persist.carry_deletes, []
    monkeypatch.setattr(persist, "carry_deletes", lambda *a, **k: (
        seen.append([p.name for p in volume.parent.iterdir() if ".candidate-" in p.name]), carry(*a, **k))[1])
    report = persist.mirror(*args)
    assert seen == [[]] and report["failed"] and report["changed"]


@pytest.mark.parametrize("compact", [False, True])
def test_a_copy_written_again_because_its_record_broke_keeps_where_it_came_from(state, compact):
    """Without the old mirror's signature, the next start beside that mirror would refuse or go back to it."""
    local, volume = state
    args = str(local), str(volume), "full", 16 << 20
    assert persist.mirror(*args, legacy_source_signature="of the old mirror", compact=compact)["changed"]
    (local / "work/edit.cu").write_text("second")
    assert persist.mirror(*args)["changed"]
    (volume / persist.MANIFEST).write_text("{")
    with pytest.raises(items.ItemError, match="damaged"):
        persist.mirror(*args)                               # another release may have written it
    assert persist.mirror(*args, rewrite=True)["changed"]
    saved = json.loads((volume / persist.MANIFEST).read_text())
    assert saved["legacy_source_signature"] == "of the old mirror"
    assert (saved["schema"] == persist.PACK_SCHEMA) is compact and persist.finish_save(str(volume))


def test_a_copy_that_is_not_whole_on_the_volume_is_written_again(state, tmp_path):
    args, previous = _saved_twice(state)
    volume = state[1]
    (volume / "work/edit.cu").write_text("s")               # cut off, though nothing changed here since
    with pytest.raises(items.ItemError):
        persist.finish_save(str(volume))
    assert persist.mirror(*args)["changed"] and persist.finish_save(str(volume))
    persist.restore(str(volume), str(tmp_path / "restored"))
    assert (tmp_path / "restored/work/edit.cu").read_text() == "second" and not previous.exists()


def test_a_start_keeps_the_copy_before_until_the_newest_one_has_opened(state, tmp_path, monkeypatch):
    _args, previous = _saved_twice(state)
    volume = state[1]
    with monkeypatch.context() as patch:
        patch.setattr(items, "import_metadata", lambda *a: (_ for _ in ()).throw(items.ItemError("x", "cannot open")))
        with pytest.raises(items.ItemError, match="cannot open"):
            persist.restore(str(volume), str(tmp_path / "failed"), commit=lambda: None)
    assert (previous / "work/edit.cu").read_text() == "first"
    persist.restore(str(volume), str(tmp_path / "opened"), commit=lambda: None)
    assert (tmp_path / "opened/work/edit.cu").read_text() == "second" and not previous.exists()


def _failing_read(monkeypatch, name):
    """The disk fails for the path ``name``, so nothing can be said about it."""
    real = {call: getattr(os, call) for call in ("stat", "lstat")}

    def failing(call):
        def read(path, *args, **kwargs):
            if isinstance(path, (str, os.PathLike)) and os.fspath(path) == str(name):
                raise OSError(errno.EIO, "Input/output error", str(name))
            return real[call](path, *args, **kwargs)
        return read
    for call in real:
        monkeypatch.setattr(os, call, failing(call))


def test_a_start_that_cannot_read_the_copy_before_refuses_instead_of_opening_empty(state, tmp_path, monkeypatch):
    """A switch stopped between its renames, so only the copy before is there, and its folder can't be read."""
    _args, previous = _saved_twice(state)
    volume = state[1]
    assert persist.finish_save(str(volume))
    os.rename(volume, previous)
    with monkeypatch.context() as patch:
        _failing_read(patch, previous)
        with pytest.raises(OSError, match="Input/output"):
            persist.restore(str(volume), str(tmp_path / "empty"))
    persist.restore(str(volume), str(tmp_path / "restored"))
    assert (tmp_path / "restored/work/edit.cu").read_text() == "second"


def test_a_file_that_cannot_be_read_is_not_taken_for_a_deletion(state, monkeypatch):
    args, _previous = _saved_twice(state)
    local, volume = state
    assert persist.finish_save(str(volume))
    (local / "work/other.cu").write_text("another edit")
    with monkeypatch.context() as patch:
        _failing_read(patch, local / "work/edit.cu")
        with pytest.raises(OSError, match="Input/output"):
            persist.mirror(*args)
    assert (volume / "work/edit.cu").read_text() == "second"
    assert "work/edit.cu" in json.loads((volume / persist.MANIFEST).read_text())["files"]


@pytest.mark.parametrize("mode", ["full", "off"])
def test_a_container_paused_before_the_switch_does_not_replace_the_saved_copy(state, monkeypatch, mode):
    """The lease was asked, and then the container stood still for longer than the answer holds."""
    args, _previous = _saved_twice(state)
    local, volume = state
    assert persist.finish_save(str(volume))
    items.remove(str(local / "data"), [("run", "r1")])
    before = {p.relative_to(volume).as_posix(): p.read_bytes() for p in volume.rglob("*") if p.is_file()}
    writing = items.writing

    def paused(data):
        now = time.time() + persist.SWITCH_WITHIN_S + 1
        monkeypatch.setattr(persist, "time", SimpleNamespace(
            time=lambda: now, monotonic=time.monotonic, sleep=time.sleep, time_ns=time.time_ns))
        return writing(data)
    with monkeypatch.context() as patch:
        patch.setattr(items, "writing", paused)
        report = persist.mirror(args[0], args[1], mode, args[3], still_mine=lambda: True)
    assert report["lease_stop"] and not report["changed"]
    assert {p.relative_to(volume).as_posix(): p.read_bytes() for p in volume.rglob("*") if p.is_file()} == before
    assert not list(volume.parent.glob(volume.name + ".*"))


@pytest.mark.parametrize("compact", [False, True])
def test_a_volume_that_refuses_hard_links_still_saves_every_edit(state, tmp_path, monkeypatch, compact):
    """A version 1 Modal Volume, which the hosted studio uses, refuses link(2) with EPERM."""
    local, volume = state
    large = {"large.bin": os.urandom(persist.PACK_LEAF + 1)}     # stays outside the archive
    items.publish(str(local / "data"), "run", "large", {}, large, kernel="kernel")
    tried = []

    def refuse(*args, **kwargs):
        tried.append(args)
        raise PermissionError(errno.EPERM, "Operation not permitted")

    for edit in ("first", "second", "third"):
        items.publish(str(local / "data"), "run", edit, {}, {"data.bin": edit.encode()}, kernel="kernel")
        with monkeypatch.context() as patch:
            patch.setattr(persist.os, "link", refuse)
            report = persist.mirror(str(local), str(volume), "full", 16 << 20, compact=compact)
        assert report["changed"] and not report["failed"], report
        persist.finish_save(str(volume))
        restored = tmp_path / edit
        persist.restore(str(volume), str(restored))
        assert items.export_metadata(str(restored / "data")) == items.export_metadata(str(local / "data"))
        assert Path(items.path(str(restored / "data"), "run", edit, "data.bin")).read_bytes() == edit.encode()
    assert len(tried) == 2              # each save after the first is refused once, then copies the rest


# ---- a save in rounds: what an edit between two rounds may do -----------------------------------------

def _between_rounds(monkeypatch, edit):
    """``edit()`` once, after the first round has written its record and before it looks for newer edits."""
    write, done = persist._write_records, []

    def edited(*a):
        write(*a)
        if not done:
            done.append(1)
            edit()
    monkeypatch.setattr(persist, "_write_records", edited)


def test_a_folder_that_becomes_a_file_between_two_rounds_is_saved_as_the_file(state, monkeypatch, tmp_path):
    local, volume = state
    folder = local / "work/kernel/tree/gen"
    (folder / "sub").mkdir(parents=True)
    (folder / "sub/x.cu").write_text("goes")

    def replaced():
        shutil.rmtree(folder)
        folder.write_text("a file now")
    _between_rounds(monkeypatch, replaced)
    report = persist.mirror(str(local), str(volume), "essentials", 16 << 20, rounds=persist.ROUNDS)
    assert report["changed"] and report["source_retries"] == 1
    assert (volume / "work/kernel/tree/gen").read_text() == "a file now"
    persist._check_promoted(str(volume))
    persist.restore(str(volume), str(tmp_path / "restored"), commit=lambda: None)
    assert (tmp_path / "restored/work/kernel/tree/gen").read_text() == "a file now"


def test_a_folder_of_a_file_that_changed_during_its_copy_may_become_a_file(state, monkeypatch):
    local, volume = state
    folder = local / "work/kernel/tree/gen"
    folder.mkdir(parents=True)
    source = folder / "x.cu"
    source.write_text("edited during its copy")
    copy = persist._copy

    def edited(src, target, mtime=None):
        copy(src, target, mtime)
        if src == str(source):
            source.write_text("another length")

    def replaced():
        if folder.is_dir():
            shutil.rmtree(folder)
            folder.write_text("a file now")
        return True
    monkeypatch.setattr(persist, "_copy", edited)
    report = persist.mirror(str(local), str(volume), "essentials", 16 << 20, compact=False, rounds=persist.ROUNDS,
                            settle=replaced)
    assert report["changed"] and report["source_retries"] == 1
    assert (volume / "work/kernel/tree/gen").read_text() == "a file now"
    persist._check_promoted(str(volume))


def test_a_later_round_never_puts_more_files_into_the_archive_than_a_start_takes(state, monkeypatch, tmp_path):
    local, volume = state
    monkeypatch.setattr(persist, "PACK_COUNT", 3)
    tree = local / "work/kernel/tree"
    tree.mkdir(parents=True)
    for i in range(3):
        (tree / f"{i}.cu").write_text("some text" * 200)
    _between_rounds(monkeypatch, lambda: [(tree / f"new{i}.cu").write_text("") for i in range(2)]
                    and heads.claim(str(local / "data"), "another"))
    report = persist.mirror(str(local), str(volume), "essentials", 16 << 20, compact=True, rounds=persist.ROUNDS)
    assert report["changed"] and report["source_retries"] == 1
    persist._check_promoted(str(volume))
    persist.restore(str(volume), str(tmp_path / "restored"), commit=lambda: None)
    assert {p.name: p.read_text() for p in (tmp_path / "restored/work/kernel/tree").iterdir()} == {
        p.name: p.read_text() for p in tree.iterdir()}


def test_a_call_log_that_is_renamed_during_a_save_is_a_newer_edit(state, monkeypatch):
    local, volume = state
    log = local / persist.ACTIVE_CALL_LOG
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text('{"call": 1}\n')
    _between_rounds(monkeypatch, lambda: os.rename(log, log.with_name("calls.1.jsonl")))
    report = persist.mirror(str(local), str(volume), "essentials", 16 << 20, defer_log=True, rounds=persist.ROUNDS)
    assert report["changed"] and not report["failed"] and report["source_retries"] == 1


@pytest.mark.parametrize("mode", ["full", "off"])
def test_a_state_whose_store_is_gone_never_empties_the_saved_copy(state, monkeypatch, mode):
    """Everything in the saved copy would pass for deleted."""
    local, volume = state
    args = str(local), str(volume), mode, 16 << 20
    assert persist.mirror(*args[:2], "full", args[3])["changed"] and not persist.finish_save(str(volume))
    before = (volume / persist.MANIFEST).read_bytes()
    (local / "work/edit.cu").write_text("edit")

    def gone():
        os.rename(local / "data", local / "data-aside")
    if mode == "off":
        gone()
        with pytest.raises(items.ItemError, match="database is missing"):
            persist.mirror(*args)
    else:
        _between_rounds(monkeypatch, gone)
        report = persist.mirror(*args, rounds=persist.ROUNDS)
        assert report["failed"] and not report["changed"] and not report.get("source_changed")
    assert (volume / persist.MANIFEST).read_bytes() == before


def test_the_last_round_makes_no_edit_wait_for_a_large_copy(state, monkeypatch):
    local, volume = state
    data = str(local / "data")
    monkeypatch.setattr(persist, "HOLD_S", 60)
    monkeypatch.setattr(persist, "HOLD_BYTES", 100)
    write, rounds = persist._write_records, []

    def published(*a):
        write(*a)
        rounds.append(1)
        items.publish(data, "run", f"large{len(rounds)}", {}, {"out.bin": b"x" * 1000}, kernel="kernel")
    monkeypatch.setattr(persist, "_write_records", published)
    report = persist.mirror(str(local), str(volume), "full", 16 << 20, rounds=persist.ROUNDS)
    assert report["source_changed"] and not report["changed"] and len(rounds) == persist.ROUNDS - 1


def test_an_old_lease_answer_in_the_last_round_is_no_lost_lease(state, monkeypatch):
    local, volume = state
    data, clock = str(local / "data"), [0.0]
    monkeypatch.setattr(persist, "HOLD_S", 60)
    write, rounds = persist._write_records, []

    def slow(*a):
        write(*a)
        rounds.append(1)
        if len(rounds) < persist.ROUNDS:
            heads.claim(data, f"k{len(rounds)}")
        else:
            clock[0] += persist.SWITCH_WITHIN_S + 1        # the last round took too long
    monkeypatch.setattr(persist, "_write_records", slow)
    monkeypatch.setattr(persist, "time", SimpleNamespace(time=lambda: time.time() + clock[0], time_ns=time.time_ns,
                                                         monotonic=time.monotonic, sleep=time.sleep))
    report = persist.mirror(str(local), str(volume), "full", 16 << 20, rounds=persist.ROUNDS, still_mine=lambda: True)
    assert len(rounds) == persist.ROUNDS and report["source_changed"] and not report.get("lease_stop")


# ---- the owner's deletion of the saved copy -----------------------------------------------------------

def test_a_deletion_that_loses_its_lease_leaves_no_order_for_the_next_holder(state):
    """The container was paused before or right after it wrote the order, and another one took over and saved."""
    local, volume = state
    assert persist.mirror(str(local), str(volume), "full", 16 << 20)["changed"]
    for answers in ([False], [True, False]):
        with pytest.raises(items.ItemError, match="lease"):
            persist.delete_saved(str(volume), still_mine=lambda answers=iter(answers): next(answers))
        assert not persist.deletion_open(str(volume)) and (volume / persist.MANIFEST).exists()


def test_a_deletion_stops_at_a_copy_that_it_cannot_read(state, monkeypatch):
    """Passed over, that copy would come back at the next start."""
    _args, previous = _saved_twice(state)
    volume, lstat = state[1], os.lstat

    def unreadable(path, *a, **k):
        if str(path) == str(previous):
            raise OSError(errno.EIO, "Input/output error")
        return lstat(path, *a, **k)
    with monkeypatch.context() as patch:
        patch.setattr(persist.os, "lstat", unreadable)
        with pytest.raises(OSError):
            persist.saved_roots(str(volume))
    persist.delete_saved(str(volume))
    assert not volume.exists() and not previous.exists()

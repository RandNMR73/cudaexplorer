"""Carried snapshots keep live kernels and erase only deleted private references."""
import json
import os
from pathlib import Path

import pytest

import persist
from lineinfo_split import items
from lineinfo_split.items import actor_refs
from lineinfo_split.serve import exptree, power_store


def state(root):
    data = str(root / 'data')
    items.prepare(data)
    items.ensure_work_layout(str(root / 'work'))
    return data


def source(root, name):
    path = root / f'work/{name}/tree/source.cu'
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b'first')
    return path


def save(local, volume):
    report = persist.mirror(str(local), str(volume), 'full', 16 << 20)
    assert report['changed'] and not report['failed'], report
    persist.finish_save(str(volume))


@pytest.mark.parametrize('change', ['event-cap', 'republication'])
@pytest.mark.parametrize('mode', ['off', 'refused'])
def test_a_carried_item_removal_keeps_its_live_kernel(tmp_path, monkeypatch, change, mode):
    local, volume, restored = [tmp_path / name for name in ('local', 'volume', 'restored')]
    data = state(local)
    items.heads.claim(data, 'quiet')
    original = source(local, 'quiet').read_bytes()
    items.publish(data, 'version', 'v_quiet', {}, {'cubin': b'saved cubin'}, kernel='quiet')
    with items.heads.update(data, 'quiet', 'current') as head:
        head['version'] = 'v_quiet'
    event = exptree.record_from_op(data, 'kernel_new', {'name': 'quiet'},
                                  {'ok': True, 'name': 'quiet', 'version_id': 'v_quiet'}, actor='person')
    assert event is not None
    saved_actor = items.heads.read(data, 'quiet', actor_refs.HEAD)
    save(local, volume)
    if change == 'event-cap':
        items.heads.claim(data, 'busy')
        monkeypatch.setattr(exptree, 'MAX_EVENTS', 2)
        for number in range(3):
            assert exptree.record_from_op(data, 'kernel_new', {'name': 'busy'},
                                         {'ok': True, 'name': 'busy', 'version_id': f'v_busy_{number}'})
        assert items.get(data, 'event', event) is None
    else:
        items.publish(data, 'version', 'v_quiet', {}, {'cubin': b'unsaved cubin'},
                      kernel='quiet', replace=True)
    if mode == 'refused':
        monkeypatch.setattr(persist, 'MAX_CAP_MB', 0)
    report = persist.mirror(str(local), str(volume), 'off' if mode == 'off' else 'full', 16 << 20)
    assert report['changed'] == (change == 'event-cap') and not report['failed'], report
    persist.finish_save(str(volume))
    persist.restore(str(volume), str(restored))
    restored_data = str(restored / 'data')
    assert 'quiet' in items.heads.kernels(restored_data)
    assert (restored / 'work/quiet/tree/source.cu').read_bytes() == original
    assert items.heads.read(restored_data, 'quiet', actor_refs.HEAD) == saved_actor
    if change == 'republication':
        # the newer bytes aren't saved, so the older ones are the only copy and stay
        assert Path(items.path(restored_data, 'version', 'v_quiet', 'cubin')).read_bytes() == b'saved cubin'
        assert items.heads.read(restored_data, 'quiet', 'current') == {'version': 'v_quiet'}
        assert not any(path.read_bytes() == b'unsaved cubin' for path in restored.rglob('cubin'))
    else:
        assert items.get(restored_data, 'event', event) is None
        assert Path(items.path(restored_data, 'version', 'v_quiet', 'cubin')).read_bytes() == b'saved cubin'


@pytest.mark.parametrize('mode', ['off', 'refused'])
def test_a_carried_delete_redacts_the_saved_power_ledger_without_saving_other_changes(tmp_path, monkeypatch, mode):
    local, volume, restored = [tmp_path / name for name in ('local', 'volume', 'restored')]
    data = state(local)
    for name in ('gone', 'kept'):
        items.heads.claim(data, name)
    ledger = local / 'data/power_artifacts.jsonl'
    gone = {'ev': 'claim', 'id': 'a' * 24, 'name': 'gone', 'run_id': 'rn_gone',
            'dir': str(local / 'work/gone/runs'), 'boundary': 'dev', 'endpoint': None, 't': 1}
    kept = dict(gone, id='b' * 24, name='kept', run_id='rn_kept', dir=str(local / 'work/kept/runs'))
    cursor = {'ev': 'cursor', 'seq': 19}
    ledger.write_text(''.join(json.dumps(row) + '\n' for row in (gone, kept, cursor)))
    save(local, volume)
    power_store.forget_kernel(data, 'gone')
    items.retire_kernels(data, ['gone'])
    # The carry may erase, but it may not copy this later private edit for the other kernel.
    ledger.write_text(ledger.read_text().replace('rn_kept', 'rn_unsaved'))
    if mode == 'refused':
        monkeypatch.setattr(persist, 'MAX_CAP_MB', 0)
    report = persist.mirror(str(local), str(volume), 'off' if mode == 'off' else 'full', 16 << 20)
    assert report['changed'] and not report['failed'], report
    persist.finish_save(str(volume))
    persist.restore(str(volume), str(restored))
    rows = [json.loads(line) for line in (restored / 'data/power_artifacts.jsonl').read_text().splitlines()]
    # the erased claim keeps no endpoint URL, only its digest (lineinfo_split/saved_endpoint.py), none here
    assert rows == [dict(ev='claim', id='a' * 24, boundary='dev', endpoint_id=None, t=1, run_id=None), kept, cursor]
    assert 'gone' not in (restored / 'data/power_artifacts.jsonl').read_text()


@pytest.mark.parametrize('replace', [False, True], ids=['in-place', 'atomic-replace'])
def test_a_cold_restore_reuses_its_bytes_but_sees_a_same_mtime_rewrite(tmp_path, monkeypatch, replace):
    local, volume, restored = [tmp_path / name for name in ('local', 'volume', 'restored')]
    data = state(local)
    items.heads.claim(data, 'k')
    source(local, 'k')
    items.publish(data, 'run', 'r_saved', {}, {'large.bin': b'payload' * 1024}, kernel='k')
    save(local, volume)
    assert persist.restore(str(volume), str(restored))
    copies = []
    copy = persist._copy
    def counted(origin, target, mtime=None):
        copies.append(origin)
        return copy(origin, target, mtime)
    monkeypatch.setattr(persist, '_copy', counted)
    report = persist.mirror(str(restored), str(volume), 'full', 16 << 20)
    assert not report['failed'] and report['copied'] == 0 and copies == [], report
    assert not report['changed'], report
    path = restored / 'work/k/tree/source.cu'
    stamp = path.stat()
    if replace:
        replacement = path.with_suffix('.new')
        replacement.write_bytes(b'later')
        replacement.replace(path)
    else:
        path.write_bytes(b'later')
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    assert persist.pending(str(restored), str(volume), 'full', 16 << 20) == {'files': 1, 'bytes': 5}
    report = persist.mirror(str(restored), str(volume), 'full', 16 << 20)
    assert report['changed'] and not report['failed'] and report['copied'] == 1, report
    assert (volume / 'work/k/tree/source.cu').read_bytes() == b'later'


def test_a_write_after_the_restored_copy_cannot_reuse_the_old_saved_bytes(tmp_path, monkeypatch):
    local, volume, restored = [tmp_path / name for name in ('local', 'volume', 'restored')]
    state(local)
    source(local, 'k')
    save(local, volume)
    copy = persist._copy
    def changed_after_copy(origin, target, mtime=None):
        copied = copy(origin, target, mtime)
        if target == str(restored / 'work/k/tree/source.cu'):
            stamp = os.stat(target)
            Path(target).write_bytes(b'later')
            os.utime(target, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        return copied
    monkeypatch.setattr(persist, '_copy', changed_after_copy)
    persist.restore(str(volume), str(restored))
    assert persist.pending(str(restored), str(volume), 'full', 16 << 20) == {'files': 1, 'bytes': 5}
    report = persist.mirror(str(restored), str(volume), 'full', 16 << 20)
    assert report['changed'] and not report['failed'] and report['copied'] == 1, report
    assert (volume / 'work/k/tree/source.cu').read_bytes() == b'later'


@pytest.mark.parametrize('mode', ['essentials', 'full'])
def test_incoming_requests_do_not_starve_a_project_snapshot(tmp_path, monkeypatch, mode):
    local, volume, restored = [tmp_path / name for name in ('local', 'volume', 'back')]
    state(local)
    src = source(local, 'k')
    log = local / 'work/.calllog/calls.jsonl'
    log.parent.mkdir()
    log.write_bytes(b'{"call":1}\n')
    copied = []
    copy = persist._copy

    def record(origin, target, mtime=None):
        if Path(origin) == src:
            with log.open("ab") as stream:
                stream.write(b'{"call":2}\n')
        copied.append(origin)
        return copy(origin, target, mtime)

    monkeypatch.setattr(persist, '_copy', record)
    report = persist.mirror(str(local), str(volume), mode, 1 << 20, rounds=persist.ROUNDS)
    assert report['changed'] and not report['failed'], report
    assert copied.count(str(src)) == 1
    assert report['signature'] == persist.signature(str(local), mode, 1 << 20)
    assert report['bytes'] == persist.select(str(local), mode, 1 << 20)['bytes']
    assert report['written']['work/.calllog/calls.jsonl'] == log.stat().st_size
    persist.finish_save(str(volume))
    persist.restore(str(volume), str(restored))
    assert (restored / 'work/.calllog/calls.jsonl').read_bytes() == log.read_bytes()
    assert (restored / 'work/k/tree/source.cu').read_bytes() == b'first'
    assert persist.pending(str(restored), str(volume), mode, 1 << 20)['files'] == 0


@pytest.mark.parametrize('race', ['edited_source', 'log_changed_again', 'hard_cap', 'metadata', 'history_evicted'])
def test_refreshing_the_call_log_does_not_publish_an_inconsistent_snapshot(tmp_path, monkeypatch, race):
    local, volume = [tmp_path / name for name in ('local', 'volume')]
    data = state(local)
    src = source(local, 'k')
    log = local / 'work/.calllog/calls.jsonl'
    log.parent.mkdir()
    log.write_bytes(b'{"call":1}\n')
    history = local / 'work/k/old.h5'
    assert persist.classify('work/k/old.h5') == 'history'
    history.write_bytes(b'run data')
    cap = persist.select(str(local), "full", 1 << 20)['bytes'] if race == 'history_evicted' else 1 << 20
    copy = persist._copy

    def record(origin, target, mtime=None):
        result = copy(origin, target, mtime)
        if Path(origin) == src:
            with log.open("ab") as stream:
                stream.write(b'{"call":2}\n')
            if race == 'edited_source':
                src.write_bytes(b'new source')
            if race == 'hard_cap':
                monkeypatch.setattr(persist, 'MAX_CAP_MB', 0)
            if race == 'metadata':
                items.heads.claim(data, 'other')
        if Path(origin) == log and race == 'log_changed_again':
            with log.open("ab") as stream:
                stream.write(b'{"call":3}\n')
        return result

    monkeypatch.setattr(persist, '_copy', record)
    report = persist.mirror(str(local), str(volume), "full", cap)
    assert report['snapshot_retry'] and report['failed'] == 1 and not report['changed'], report
    assert not volume.exists()
    assert not list(tmp_path.glob("volume.candidate-*"))


def test_restoring_another_store_discards_receipts_without_losing_later_changes(tmp_path):
    local, volume, restored, other = [tmp_path / name for name in ('local', 'volume', 'restored', 'other')]
    state(local)
    source(local, 'k')
    save(local, volume)
    persist.restore(str(volume), str(restored))
    source(restored, 'other').write_bytes(b'new source')
    report = persist.mirror(str(restored), str(volume), 'full', 16 << 20)
    assert report['changed'] and not report['failed'] and report['copied'] == 1, report
    persist.finish_save(str(volume))
    persist.restore(str(volume), str(other))
    assert all(Path(path).is_relative_to(other) for path in persist._RESTORED_STAMPS)
    assert persist.pending(str(other), str(volume), 'full', 16 << 20) == {'files': 0, 'bytes': 0}
    path = other / 'work/k/tree/source.cu'
    stamp = path.stat()
    path.write_bytes(b'later')
    os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    report = persist.mirror(str(other), str(volume), 'full', 16 << 20)
    assert report['changed'] and not report['failed'] and report['copied'] == 1, report
    assert (volume / 'work/k/tree/source.cu').read_bytes() == b'later'


@pytest.mark.parametrize("packed", [False, True])
@pytest.mark.parametrize("change", ["append", "busy", "rewrite", "replacement", "truncate", "source", "final"])
def test_compact_background_log_cannot_starve_an_edit(tmp_path, monkeypatch, change, packed):
    local, volume, restored = [tmp_path / name for name in ("local", "volume", "back")]
    if not packed:
        monkeypatch.setattr(persist, "PACK_COUNT", 1)  # the smaller source fills the archive
    state(local)
    src = source(local, "k")
    log = local / persist.ACTIVE_CALL_LOG
    log.parent.mkdir()
    original = b'{"n":1}\n'
    addition = b'{"n":3}\n'
    log.write_bytes(original)
    pack = persist._pack
    signature = persist._signature_and_metadata

    def append_while_signing(selection):
        result = signature(selection)
        with log.open("ab") as out:
            out.write(b'{"n":2}\n')
        return result

    def concurrent_activity(*args):
        pack(*args)
        if change == "source":
            src.write_bytes(b"third")
        if change == "rewrite":
            log.write_bytes(b'{"n":0}\n')
        elif change == "replacement":
            log.rename(log.parent / "old.jsonl")
            log.write_bytes(original)
        elif change == "truncate":
            log.write_bytes(b"")
            return
        with log.open("ab") as out:
            out.write(addition)

    def save(*, final=False):
        return persist.mirror(str(local), str(volume), "full", 16 << 20, compact=True, defer_log=not final)

    assert save()["changed"]
    assert (volume / persist.ACTIVE_CALL_LOG).is_file() is not packed
    source_bytes = src.read_bytes()
    src.write_bytes(b"second")
    with monkeypatch.context() as scope:
        if change == "busy":
            scope.setattr(persist, "_signature_and_metadata", append_while_signing)
        scope.setattr(persist, "_pack", concurrent_activity)
        result = save(final=change == "final")
    append_only = change in {"append", "busy"}
    latest = original + (b'{"n":2}\n' if change == "busy" else b"") + addition
    if append_only:
        assert result["changed"] and result["log_pending"] and not result["failed"]
        assert persist.finish_save(str(volume))
        pending = persist.pending(str(local), str(volume), "full", 16 << 20, paths=True)
        assert pending["paths"] == {persist.ACTIVE_CALL_LOG: len(latest)}
    else:
        assert result["source_changed"] and result["failed"] and not result["changed"]
        assert not persist.finish_save(str(volume))
    persist.restore(str(volume), str(restored))
    assert (restored / persist.ACTIVE_CALL_LOG).read_bytes() == original
    assert (restored / src.relative_to(local)).read_bytes() == (b"second" if append_only else source_bytes)
    if append_only:
        assert save(final=True)["changed"]
        assert persist.finish_save(str(volume))
        persist.restore(str(volume), str(tmp_path / "newest"))
        assert (tmp_path / "newest" / persist.ACTIVE_CALL_LOG).read_bytes() == latest

import errno
import json
import os
from pathlib import Path
import sqlite3
import time

import pytest

import persist
from lineinfo_split import items  # noqa: E402  (the studio image's PYTHONPATH holds it, as units.toml does)
from lineinfo_split.items import views


def put(root, rel, size, age=0.0):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    t = time.time() - age
    os.utime(p, (t, t))
    return p


def _manifest(volume):
    return json.loads((volume / persist.MANIFEST).read_text())


def _bytes(volume):
    return {str(path.relative_to(volume)): path.read_bytes()
            for path in volume.rglob("*") if path.is_file()}


def _stamp_charge(local):
    return sum((local / path).stat().st_size for path in ("data/format.json", "work/format.json"))


def _publish(data, kind, iid, meta, files=None, *, kernel="k", **kwargs):
    if kernel is not None:
        items.heads.claim(data, kernel)
    return items.publish(data, kind, iid, meta, files, kernel=kernel, **kwargs)


def _save(local, volume, mode="essentials", cap=1 << 20):
    """Save, and finish the save only when the copy is whole. test_save_hardening.py covers the lease."""
    report = persist.mirror(str(local), str(volume), mode, cap)
    if (report["changed"] and not report.get("failed") and not report.get("refused")
            and not report.get("stopped") and not report.get("lease_stop")):
        persist.finish_save(str(volume))
    return report


@pytest.mark.parametrize("rel,kind", [
    ("data/gemm.json", "essential"), ("data/versions/v_1.cubin", "essential"),
    ("data/store/old.db", "skip"), ("data/settings.json", "essential"),
    ("data/ktime/rn_1.json", "history"), ("data/ncu_reports/a.ncu-rep", "history"),
    ("data/sasstrace/x/y.bin", "history"), ("data/k__f.abc.trace.json", "history"),
    ("data/.durability/pending/k/1.json", "skip"),
    ("data/.durability/retired/k/version.v_old/artifact.json", "skip"),
    ("work/.durability/pending/k/1.json", "skip"),
    ("work/live/runs/a.h5", "skip"), ("data/index.json.lock", "skip"),
    ("work/gemm_live/gemm_live.cu", "essential"), ("work/gemm_live/plans/sgemm.toml", "essential"),
    ("work/gemm_live/plans/sgemm.resolved.json", "essential"),
    ("work/gemm_live/patches.json", "essential"), ("work/gemm_live/gemm_live.p2.cubin", "essential"),
    ("work/gemm_live/launch_spec.json", "essential"), ("work/gemm_live/bench_ledger.json", "essential"),
    ("work/gemm_live/runs/rn_1.h5", "skip"), ("work/gemm_live/orig.cubin", "essential"),
    ("work/gemm_live/split.ptx", "essential"), ("work/gemm_live/shadow/x.cubin", "history"),
    ("work/gemm_live/gemm_live.inline_sass.json", "essential"),
    ("work/gemm_live/tree_record.json", "essential"), ("work/gemm_live/compile_failed.json", "essential"),
    ("work/gemm_live/ktime_marks.json", "essential"),
    ("work/gemm_live/.twin-stated.json", "essential"),
    ("work/gemm_live/made_via_mcp.json", "essential"),
    ("work/gemm_live/person_touched.json", "essential"),
    ("work/sf/sf.cu.orig", "essential"),
    ("work/p__t/tree/k.cu.orig", "essential"), ("work/p__t/tree/data/table.bin", "essential"),
    ("work/gemm_live/inlinesass/verify.p2.json", "history"),
    ("work/imp__axpby/import.json", "essential"), ("work/imp__axpby/launches/l_1.json", "essential"),
    ("work/imp__axpby/import.pending.json", "essential"),
    ("work/imp__axpby/launches/l_1/arg0.bin", "essential"),
    ("work/gemm_live/plans/sgemm.eval.lock", "skip"), ("work/gemm_live/plans/sgemm.eval.want.lock", "skip"),
    ("data/projects/p1.plans/t1/k.eval.want.lock", "skip"),
    ("data/notes.sqlite-wal", "skip"), ("work/.basic.buildlock", "skip"),
    # KernelScope's call log (serve/calllog.py) survives a restart; other work dot-dirs are never saved
    ("work/.calllog/calls.jsonl", "essential"),
    ("work/.calllog/calls-20261014T064001123456Z.jsonl", "essential"),
    ("work/.stages/stage_ledger.jsonl", "skip"), ("work/gemm/.calllog/x.jsonl", "skip"),
    ("data/x.json.tmp.12", "skip"), ("other/x", "skip"),
    # the key KernelBox endpoints are digested under lives outside the store
    # (lineinfo_split/saved_endpoint.py), and a key file in a work dir is never saved
    ("work/.endpoint-key", "skip"),
    # what a person or an agent made and no build makes again
    ("work/gemm/sweeps/sw_0123456789abcdef.json", "sweep"), ("work/gemm/sweeps/.cap200", "essential"),
    ("work/compileiq_campaigns.json", "essential"), ("work/gemm/compileiq/ab12.acf", "essential"),
    ("work/gemm/posted_tree.json", "essential"), ("work/imp/ir/0.nvvm", "essential"),
    ("work/imp/ir/by-sha/ab12", "essential"),
    # a file laid beside a source, also under a name that no list here has
    ("work/gemm/table.bin", "essential"), ("work/gemm/notes.md", "essential"),
    ("work/gemm/a_new_record.json", "essential"), ("work/gemm/mine/table.dat", "essential"),
    # but not what a build or a run leaves there, and no hidden file
    ("work/gemm/run.h5", "history"), ("work/gemm/x.trace.json", "history"),
    ("work/gemm/.env", "history"), ("work/gemm/.staging.x.cubin", "history"),
    ("work/gemm/build_memo.json", "history"), ("work/gemm/gemm.inline_sass.json.staged", "history"),
    ("work/gemm/mine/run.log", "history"), ("work/gemm/trace/kfn/dump.bin", "history"),
    ("work/captures/v_1/k/run-1/a.bin", "history"), ("work/gemm.supersede", "history"),
    # a climb's folder holds the secret of its hidden inputs
    ("work/.climb/gemm/climb.json", "skip"), ("work/.climb/gemm/journal.jsonl", "skip")])
def test_classify(rel, kind):
    assert persist.classify(rel) == kind


def test_essentials_mode_keeps_no_history(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/gemm.json", 100)
    put(local, "data/ktime/rn_1.json", 100)
    put(local, "work/k/.products/derived.bin", 100)
    report = _save(local, vol)
    assert report["changed"] and not report["failed"]
    assert set(_manifest(vol)["files"]) == {"data/format.json", "work/format.json", "data/gemm.json"}
    assert not _save(local, vol)["changed"]


def test_a_save_keeps_a_kernels_verdicts_but_not_its_other_products(tmp_path):
    """The schedule verdicts in .products/verdicts are made by no build or run again."""
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "work/k/.products/verdicts/ab/v.json", 100)
    put(local, "work/k/.products/derived.bin", 100)
    put(local, "work/k/.products/cache/x.bin", 100)
    report = _save(local, vol)
    assert report["changed"] and not report["failed"]
    assert set(_manifest(vol)["files"]) == {"data/format.json", "work/format.json",
                                            "work/k/.products/verdicts/ab/v.json"}
    assert persist.classify("work/k/.products/derived.bin") == "skip"


def test_full_mode_evicts_the_oldest_history_to_fit_the_cap(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    base = _stamp_charge(local)
    put(local, "data/gemm.json", 400)
    put(local, "data/ktime/old.json", 300, age=100)
    put(local, "data/ktime/new.json", 300, age=1)
    report = _save(local, vol, "full", base + 900)
    assert report["evicted"] == 1 and report["bytes"] == base + 700
    assert report["bytes"] <= base + 900
    assert (vol / "data/ktime/new.json").read_bytes() == b"x" * 300
    assert not (vol / "data/ktime/old.json").exists()


def test_lowering_the_mode_or_cap_shrinks_the_volume(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/gemm.json", 100)
    put(local, "data/ncu_reports/a.ncu-rep", 5000)
    full = _save(local, vol, "full")
    assert full["bytes"] == _stamp_charge(local) + 5100
    essentials = _save(local, vol)
    assert essentials["changed"] and essentials["bytes"] == _stamp_charge(local) + 100
    assert not (vol / "data/ncu_reports/a.ncu-rep").exists()
    before = _bytes(vol)
    put(local, "data/not-saved.json", 30)
    off = persist.mirror(str(local), str(vol), "off", 1 << 20)
    assert not off["changed"] and _bytes(vol) == before
    assert persist.saved_usage(str(vol)) == sum(len(blob) for blob in before.values())


def test_restoring_independent_files_overlaps_and_preserves_the_serial_result(tmp_path, monkeypatch):
    import threading

    local, vol = tmp_path / "local", tmp_path / "vol"
    _state(local)
    for n in range(41):
        put(local, f"data/row{n}.json", n + 1)
    _save(local, vol)
    first, second = tmp_path / "serial", tmp_path / "parallel"
    count = persist.restore(str(vol), str(first), workers=1)
    assert count >= 41
    real_copy = persist._copy
    together = threading.Barrier(2)
    copies = []

    def copy(source, target):
        copies.append(target)
        if len(copies) <= 2:
            together.wait(timeout=10)
        return real_copy(source, target)

    monkeypatch.setattr(persist, "_copy", copy)
    assert persist.restore(str(vol), str(second), workers=2) == count == len(copies)
    # Each restore builds a new local SQLite store. Compare the saved payloads byte for byte.
    files = _manifest(vol)["files"]
    assert len(files) == count
    for name in files:
        assert (first / name).read_bytes() == (second / name).read_bytes() == (vol / name).read_bytes()
    assert all(Path(name).is_relative_to(second) for name in persist._RESTORED_STAMPS)
    assert persist.pending(str(second), str(vol), "essentials", 1 << 20) == {"files": 0, "bytes": 0}


def test_failed_parallel_restore_keeps_the_previous_receipts(tmp_path, monkeypatch):
    local, vol = tmp_path / "local", tmp_path / "vol"
    _state(local)
    put(local, "data/item.json", 45)
    _save(local, vol)
    persist.restore(str(vol), str(tmp_path / "ok"))
    stamps = persist._RESTORED_STAMPS
    real_copy = persist._copy

    def changed(source, target):
        copied = real_copy(source, target)
        if source.endswith("/item.json"):
            Path(source).write_bytes(b"changed")
        return copied

    monkeypatch.setattr(persist, "_copy", changed)
    with pytest.raises(items.ItemError, match="changed during restore"):
        persist.restore(str(vol), str(tmp_path / "partial"), workers=2)
    assert persist._RESTORED_STAMPS is stamps


@pytest.mark.parametrize("name", ["data/item.json/part", "work//bad", "data/./item.json"])
def test_all_destinations_are_checked_before_any_copy(tmp_path, monkeypatch, name):
    local, vol = tmp_path / "local", tmp_path / "vol"
    _state(local)
    put(local, "data/item.json", 45)
    _save(local, vol)
    manifest = _manifest(vol)
    manifest["files"][name] = [1, 0]
    (vol / persist.MANIFEST).write_text(json.dumps(manifest))
    monkeypatch.setattr(persist, "_copy", lambda *args: pytest.fail("copied before validating"))
    with pytest.raises(items.ItemError, match="saved (file|mirror)"):
        persist.restore(str(vol), str(tmp_path / "restored"), workers=2)


def test_essentials_over_the_cap_keep_saving_and_warn(tmp_path):
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "back"
    _state(local)
    put(local, "data/gemm.json", 100)
    _save(local, vol)
    put(local, "data/big.json", 2 << 20)
    put(local, "data/ktime/optional.json", 50)
    report = _save(local, vol, "full", 1 << 20)
    assert not report["refused"] and report["changed"] and not report["failed"]
    assert report["bytes"] > 1 << 20 and "over the" in report["warning"]
    assert not (vol / "data/ktime/optional.json").exists() and report["evicted"] == 1
    persist.restore(str(vol), str(back))
    assert (back / "data/gemm.json").read_bytes() == b"x" * 100
    assert (back / "data/big.json").read_bytes() == b"x" * (2 << 20)


def test_the_real_volume_layout_one_version_past_the_cap(tmp_path):
    local = tmp_path / "l"
    data = _state(local)
    items.heads.claim(data, "k")
    mib = 1 << 20
    # Native payloads remain sparse: this measures real declared file sizes,
    # without allocating or copying a gigabyte of fixture bytes.
    with items.stage(data, "version", "v_current", {}, kernel="k") as staged:
        for name, size in {"artifacts.bin": 562*mib, "blobs.bin": 338*mib,
                           "cubins.bin": 37*mib, "catalogs.bin": 73*mib}.items():
            with open(staged.file(name), "wb") as stream:
                stream.truncate(size)
    cap = 1024 * mib
    selection = persist.select(str(local), "essentials", cap)
    assert not selection["refused"] and 1000*mib < selection["bytes"] < cap
    assert selection["warning"] and "%" in selection["warning"]
    with items.stage(data, "version", "v_new", {}, kernel="k") as staged:
        with open(staged.file("new.artifact"), "wb") as stream:
            stream.truncate(30*mib)
    selection = persist.select(str(local), "essentials", cap)
    relative = os.path.relpath(items.path(data, "version", "v_new", "new.artifact"), local)
    assert not selection["refused"] and relative in selection["keep"]
    assert "over the" in selection["warning"] and selection["bytes"] > cap


def test_a_quiet_copy_has_no_warning(tmp_path):
    local = tmp_path / "l"
    _state(local)
    put(local, "data/gemm.json", 100)
    assert persist.select(str(local), "essentials", 1000)["warning"] is None
    put(local, "data/big.json", 700)
    selection = persist.select(str(local), "essentials", 1000)
    assert 800 <= selection["ess_bytes"] < 1000
    assert "%" in selection["warning"]


def test_full_mode_filling_the_cap_with_history_is_not_a_warning(tmp_path):
    local = tmp_path / "l"
    _state(local)
    base = _stamp_charge(local)
    put(local, "data/gemm.json", 100)
    put(local, "data/ktime/optional.json", 850)
    selection = persist.select(str(local), "full", base + 1000)
    assert selection["bytes"] == base + 950 and selection["warning"] is None


def test_essentials_past_the_hard_maximum_are_refused_by_name(tmp_path, monkeypatch):
    monkeypatch.setattr(persist, "MAX_CAP_MB", 1)
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/gemm.json", 100)
    _save(local, vol)
    before = _bytes(vol)
    put(local, "data/big.json", 2 << 20)
    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20)
    assert not report["changed"] and report["refused"]
    assert "hard maximum" in report["refused"] and "1 MiB" in report["refused"]
    assert "delete" in report["refused"].lower() and report["warning"] == report["refused"]
    assert _bytes(vol) == before


def test_a_saved_copy_larger_than_the_cap_restores_and_survives_the_next_sync(tmp_path):
    local, vol, fresh = tmp_path / "l", tmp_path / "v", tmp_path / "f"
    _state(local)
    put(local, "data/a.json", 600)
    put(local, "data/b.json", 600)
    _save(local, vol, cap=5000)
    persist.restore(str(vol), str(fresh))
    report = _save(fresh, vol, cap=1000)
    assert not report["refused"] and "over the" in report["warning"]
    assert (vol / "data/a.json").read_bytes() == b"x" * 600
    assert (vol / "data/b.json").read_bytes() == b"x" * 600


def test_the_newest_saved_change_is_the_restored_state_time(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    old = put(local, "data/old.json", 10, age=500)
    newest = put(local, "data/new.json", 10, age=30)
    for stamp in (local / "data/format.json", local / "work/format.json"):
        os.utime(stamp, (old.stat().st_mtime, old.stat().st_mtime))
    _save(local, vol)
    assert abs(persist.newest_mtime(str(vol)) - newest.stat().st_mtime) < .001
    assert persist.newest_mtime(str(tmp_path / "empty")) is None


def test_sqlite_is_copied_consistently_and_its_wal_changes_are_seen(tmp_path):
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "b"
    data = _state(local)
    with items.database.connection(data) as database:
        database.execute("PRAGMA wal_autocheckpoint=0")
        _publish(data, "run", "first", {"value": 1}, {"out": b"first"})
        _save(local, vol)
        _publish(data, "run", "second", {"value": 2}, {"out": b"second"})
        wal = Path(items.database.filename(data) + "-wal")
        assert wal.is_file() and wal.stat().st_size > 0
        _save(local, vol)
        assert _manifest(vol)["metadata"] == items.export_metadata(data)
    assert all(not relative.endswith(("store.sqlite", "store.sqlite-wal", "store.sqlite-shm"))
               for relative in _manifest(vol)["files"])
    persist.restore(str(vol), str(back))
    assert items.get(str(back / "data"), "run", "first")["meta"] == {"value": 1}
    assert items.get(str(back / "data"), "run", "second")["meta"] == {"value": 2}
    assert items.export_metadata(str(back / "data")) == items.export_metadata(data)


def test_restore_brings_the_mirror_back(tmp_path):
    from lineinfo_split import versions
    local, vol, fresh = tmp_path / "l", tmp_path / "v", tmp_path / "f"
    data = _state(local)
    items.heads.claim(data, "k")
    artifact = {"schema": "lineinfo-split/artifact@1", "kernel": "k", "arch": "sm_89",
                "parts": [], "functions": {}, "orig_source": "__global__ void k(){}"}
    cubin = local / "work/k/orig.cubin"
    cubin.parent.mkdir(parents=True)
    cubin.write_bytes(b"exact frozen binary")
    descriptor = versions.snapshot_version(data, artifact, artifact_file="k.json", cubin_path=str(cubin))
    _save(local, vol)
    persist.restore(str(vol), str(fresh))
    restored = str(fresh / "data")
    assert items.export_metadata(restored) == items.export_metadata(data)
    assert versions.current_version(restored, "k") == descriptor["id"]
    assert json.loads(items.read_payload(versions.current_artifact_path(restored, "k.json"))) == artifact
    assert Path(versions.resource_path(restored, descriptor, "cubin")).read_bytes() == b"exact frozen binary"
    assert items.database.state(restored)[0] != items.database.state(data)[0]


def test_settings_are_bounded():
    assert persist.check_settings("full", "2048") == ("full", 2048)
    for bad in [("all", 100), ("full", 10), ("full", persist.MAX_CAP_MB + 1), ("full", "x")]:
        with pytest.raises(ValueError):
            persist.check_settings(*bad)


def test_the_sqlite_wal_counts_against_the_cap(tmp_path):
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "b"
    _state(local)
    path = local / "work/k/tree/authored.sqlite"
    path.parent.mkdir(parents=True)
    connection = sqlite3.connect(path)
    try:
        connection.execute("PRAGMA journal_mode=wal")
        connection.execute("PRAGMA wal_autocheckpoint=0")
        connection.execute("CREATE TABLE authored(value)")
        connection.executemany("INSERT INTO authored VALUES (?)", [(b"x"*4096,)] * 600)
        connection.commit()
        wal = Path(str(path) + "-wal")
        before = wal.read_bytes()
        assert len(before) > 1 << 20
        report = _save(local, vol, cap=1 << 20)
        assert not report["refused"] and "over the" in report["warning"]
        relative = str(wal.relative_to(local))
        assert _manifest(vol)["files"][relative][0] == len(before)
        assert (vol / relative).read_bytes() == before
        persist.restore(str(vol), str(back))
        with sqlite3.connect(back / path.relative_to(local)) as restored:
            assert restored.execute("SELECT COUNT(*) FROM authored").fetchone() == (600,)
    finally:
        connection.close()


@pytest.mark.parametrize("mixed", [False, True])
def test_large_candidates_overlap_remote_writes_and_check_every_file(tmp_path, monkeypatch, mixed):
    import threading
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    for i in range(135):
        put(local, f"data/k{i}.json", i + 1)
    caller = threading.current_thread()
    joined = threading.Event()
    guard = threading.Lock()
    active, peak = 0, 0
    copy = persist._copy

    def tracked(src, dst, mtime=None):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
            if active >= 2:
                joined.set()
        try:
            if threading.current_thread() != caller:
                assert joined.wait(10)
            return copy(src, dst, mtime)
        finally:
            with guard:
                active -= 1

    monkeypatch.setattr(persist, "_copy", tracked)
    if mixed:
        # Leave a partial batch of separate files in addition to the archive.
        monkeypatch.setattr(persist, "PACK_LEAF", 112)
        # The folder's own order can leave the first large file alone in its group, with none to overlap.
        walk = persist._walk
        monkeypatch.setattr(persist, "_walk", lambda root: sorted(walk(root), key=lambda f: Path(f[1]).stat().st_size))
    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20, compact=mixed)
    assert report["changed"] and not report["failed"]
    assert 2 <= peak <= 8 and not active
    manifest = _manifest(vol)
    assert report["copied"] == len(manifest["files"])
    if mixed:
        assert 2 <= len(manifest["files"]) - len(manifest["packed"]) < persist.BATCH
        dest = tmp_path / "restored"
        persist.restore(str(vol), str(dest))
    else:
        dest = vol
    for i in range(135):
        assert (dest / f"data/k{i}.json").read_bytes() == b"x" * (i + 1)


@pytest.mark.parametrize("change", ["mid_copy", "metadata", "disk", "lease", "shutdown"])
def test_an_interrupted_large_save_finishes_workers_and_keeps_the_old_snapshot(tmp_path, monkeypatch, change):
    import threading
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/original.json", 9)
    _save(local, vol)
    accepted = _bytes(vol)
    files = [put(local, f"data/k{i}.json", 12) for i in range(130)]
    changed = threading.Event()
    copy = persist._copy

    def tracked(src, dst, mtime=None):
        result = copy(src, dst, mtime)
        if Path(src) == files[0]:
            if change == "mid_copy":
                files[0].write_bytes(b"new contents")
            if change == "disk":
                raise OSError("save storage unavailable")
            if change == "metadata":
                items.heads.claim(str(local / "data"), "later")
            changed.set()
        return result

    monkeypatch.setattr(persist, "_copy", tracked)
    def lease():
        return change != "lease" or not changed.is_set()
    def stop():
        return change == "shutdown" and changed.is_set()
    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20, still_mine=lease, should_stop=stop)
    if change == "lease":
        assert report["lease_stop"]
    elif change == "shutdown":
        assert report["stopped"]
    else:
        assert report["snapshot_retry"] and report["failed"] == 1
        if change == "disk":
            assert report["failed_files"][0]["file"] == "data/k0.json"
    assert not report["changed"] and _bytes(vol) == accepted
    assert not list(tmp_path.glob("v.candidate-*"))


def test_the_lease_is_checked_per_batch_and_a_lost_one_stops_the_mirror(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/prior.json", 20)
    _save(local, vol)
    before = _bytes(vol)
    for i in range(10):
        put(local, f"data/k{i}.json", 10)
    checks = []
    def still_mine():
        checks.append(True)
        return len(checks) < 2
    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20,
                            still_mine=still_mine, batch=4)
    assert report["lease_stop"] and not report["changed"]
    assert _bytes(vol) == before and not list(tmp_path.glob("v.candidate-*"))


def test_small_files_use_one_remote_read_per_batch_plus_one_before_publication(tmp_path, monkeypatch):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    for i in range(130):
        put(local, f"data/k{i}.json", 10)
    # Freeze only the clock used to bound a copy batch.
    from types import SimpleNamespace
    monkeypatch.setattr(persist, "time", SimpleNamespace(monotonic=lambda: 10, time=time.time, time_ns=time.time_ns))
    checks = []

    def owns():
        checks.append(len(list(tmp_path.glob("v.candidate-*/" + persist.MANIFEST))))
        return True

    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20, still_mine=owns)
    assert report["changed"] and not report["failed"]
    count = len(_manifest(vol)["files"])
    assert checks == [0] * ((count + persist.BATCH - 1) // persist.BATCH) + [1]


def test_a_slow_file_forces_a_new_lease_read_before_the_next_copy(tmp_path, monkeypatch):
    from types import SimpleNamespace

    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    for i in range(3):
        put(local, f"data/k{i}.json", 10)
    now = [1.0]
    monkeypatch.setattr(persist, "time", SimpleNamespace(monotonic=lambda: now[0], time=time.time, time_ns=time.time_ns))

    def progress(_phase):
        now[0] += 1.2

    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20,
                            still_mine=lambda: now[0] < 2, progress=progress)
    assert report["lease_stop"] and report["copied"] == 1
    assert not vol.exists() and not list(tmp_path.glob("v.candidate-*"))


def test_lease_lost_at_publication_never_replaces_an_accepted_snapshot(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/k.json", 10)
    _save(local, vol)
    previous = _bytes(vol)
    put(local, "data/k.json", 20)

    def owns():
        return not any(tmp_path.glob("v.candidate-*/" + persist.MANIFEST))

    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20, still_mine=owns)
    assert report["lease_stop"] and _bytes(vol) == previous
    assert not list(tmp_path.glob("v.candidate-*"))


def test_pending_names_what_the_mirror_lacks(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/a.json", 100)
    _save(local, vol)
    assert persist.pending(str(local), str(vol), "essentials", 1 << 20) == {"files": 0, "bytes": 0}
    put(local, "data/b.json", 250)
    put(local, "data/ktime/rn.json", 999)
    assert persist.pending(str(local), str(vol), "essentials", 1 << 20) == {"files": 1, "bytes": 250}


def test_the_local_signature_sees_an_essential_change_not_history(tmp_path):
    local = tmp_path / "l"
    _state(local)
    put(local, "data/a.json", 100)
    initial = persist.signature(str(local), "essentials", 1 << 20)
    put(local, "data/ktime/rn.json", 10)
    assert persist.signature(str(local), "essentials", 1 << 20) == initial
    put(local, "work/k/k.cu", 10)
    assert persist.signature(str(local), "essentials", 1 << 20) != initial


def test_the_mirror_reports_the_signature_of_what_it_selected(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/a.json", 100)
    report = _save(local, vol)
    assert report["signature"] == persist.signature(str(local), "essentials", 1 << 20)


def test_the_save_cadence_defaults():
    assert persist.IDLE_S == 2 and persist.MAX_INTERVAL_S == 20


@pytest.mark.parametrize("rel,kind", [
    ("work/llama/shadow/llama.cu", "history"), ("work/llama/shadow/ggml/ggml.h", "history"),
    ("work/llama/sh_0004/llama.cu", "history"), ("work/llama/modidwit/llama.cu", "history"),
    ("work/llama/scan/common.h", "history"), ("work/llama/ctadvisor/tree/train.cu", "history"),
    ("work/llama/trace/kfn/shadow_tree/llama.cu", "history"),
    ("work/llama/main_q/shadow/parts.cu", "history"),
    ("work/llama/refine/ab12cd34/llama.cu", "history"), ("work/llama/source_tree.ab12cd34/llama.cu", "history"),
    ("work/llama/ktime-tmp.ab12cd34/llama.cu", "history"), ("work/llama/crossval/seed.bin", "history"),
    # hidden build scratch is never saved (persist.py:skipped_dir)
    ("work/llama/.nvcc_out_x1/llama.cu", "skip"), ("work/.build/llama/llama.cu", "skip"),
    ("work/llama/inlinesass/.op.3/k.cu", "skip"),
    ("work/llama/llama.cu", "essential"), ("work/llama/tree/ggml/ggml.h", "essential"),
    ("work/llama/plans/fwd.toml", "essential"), ("work/scan/scan.cu", "essential"),
    ("work/shadow/shadow.cu", "essential"), ("work/sh_0001/sh_0001.cu", "essential"),
    ("work/scan/plans/x.toml", "essential"), ("work/llama/llama.cubin", "essential"),
    ("work/llama/tree/scan/x.cuh", "essential"), ("work/llama/tree/.cuda/defs.h", "essential"),
    ("work/llama/plans/scan/x.toml", "essential"), ("work/llama/tree/shadow/x.h", "essential"),
    ("work/llama/tree/sh_0001/x.cu", "essential"), ("work/llama/tree/a/modidwit/m.cu", "essential"),
    ("work/llama/tree/ctadvisor/c.cu", "essential"), ("work/llama/plans/.v/p.toml", "essential"),
    ("work/llama/tree/trace/f/shadow_tree/t.cu", "essential"),
    ("work/llama/main_q/sub/shadow/parts.cu", "essential")])
def test_build_scratch_is_not_an_essential(rel, kind):
    assert persist.classify(rel) == kind


def test_a_build_rewriting_its_scratch_leaves_the_essentials_save_alone(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "work/llama/llama.cu", 100)
    put(local, "work/llama/.products/derived.bin", 100)
    _save(local, vol)
    signature = persist.signature(str(local), "essentials", 1 << 20)
    put(local, "work/llama/.products/derived.bin", 200)
    assert persist.signature(str(local), "essentials", 1 << 20) == signature
    assert not _save(local, vol)["changed"]
    assert not (vol / "work/llama/.products").exists()


# What a person or an agent made, where KernelScope reads it, each with a mode that a restore must give back.
AUTHORED = {"work/k/sweeps/sw_0123456789abcdef.json": 0o644, "work/k/sweeps/.cap200": 0o644,
            "work/k/compileiq/ab12.cubin": 0o600, "work/k/compileiq/ab12.acf": 0o600,
            "work/k/compileiq/ab12.json": 0o600, "work/k/posted_tree.json": 0o600, "work/k/ir/0.nvvm": 0o600,
            "work/k/ir/by-sha/ab12": 0o600, "work/k/table.bin": 0o644, "work/k/notes.md": 0o644,
            "work/k/mine/table.dat": 0o644}
CAMPAIGNS = "work/compileiq_campaigns.json"


def _campaign(kernel):
    """A row as serve/compileiq_ops.py:_record writes it."""
    return {"actor": "agent:a", "boundary": "modal", "name": kernel, "function": "f", "started_ns": 1}


def test_what_people_made_is_saved_restored_in_place_and_deleted_with_its_kernel(tmp_path):
    local, vol, back, after = (tmp_path / name for name in ("l", "v", "b", "a"))
    data = _state(local)
    for kernel in ("k", "kept"):
        items.heads.claim(data, kernel)
    for rel, mode in AUTHORED.items():
        put(local, rel, 50, age=5000).chmod(mode)
    put(local, "work/kept/table.bin", 50)
    (local / CAMPAIGNS).write_text(json.dumps({"schema": "lineinfo-split/compileiq-campaigns@1", "campaigns": {
        "a": _campaign("k"), "b": dict(_campaign("kept"), function="k")}}))      # a function may be called like a kernel
    report = _save(local, vol)
    assert report["changed"] and not report["failed"] and report["warning"] is None, report
    persist.restore(str(vol), str(back))
    for rel, mode in AUTHORED.items():
        was, now = (local / rel).stat(), (back / rel).stat()
        assert (back / rel).read_bytes() == b"x" * 50 and now.st_mode & 0o777 == mode, rel
        assert abs(now.st_mtime - was.st_mtime) < 1, rel
    assert (back / CAMPAIGNS).read_bytes() == (local / CAMPAIGNS).read_bytes()

    # the kernel's delete takes all of it out of the saved copy, even while saving is off
    items.retire_kernels(data, ["k"], paths=[str(local / "work/k")])
    assert _save(local, vol, "off")["changed"]
    assert not [rel for rel in _manifest(vol)["files"] if rel.startswith("work/k/")]
    persist.restore(str(vol), str(after))
    assert not (after / "work/k").exists() and (after / "work/kept/table.bin").exists()
    assert json.loads((after / CAMPAIGNS).read_text())["campaigns"] == {"b": dict(_campaign("kept"), function="k")}


def _sweeps(local, *sizes):
    """Stored sweeps of these sizes, the first one the oldest: their paths in the state."""
    rels = [f"work/k/sweeps/sw_{n:016x}.json" for n in range(len(sizes))]
    for n, (rel, size) in enumerate(zip(rels, sizes)):
        put(local, rel, size, age=1000 - n)
    return rels


def _saved_sweeps(files):
    return sorted(rel for rel in files if "/sweeps/" in rel)


def test_the_sweeps_limit_keeps_the_newest_and_says_what_it_left_out(tmp_path, monkeypatch):
    monkeypatch.setattr(persist, "SWEEPS_CAP_MB", 1)
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    rels = _sweeps(local, 10, 400 << 10, 400 << 10, 400 << 10)      # the oldest would fit, but a newer one didn't
    others = ("data/gemm.json", "work/k/k.cu", "work/k/table.bin")
    for rel in others:
        put(local, rel, 2 << 20, age=9000)
    report = _save(local, vol, cap=64 << 20)
    assert report["changed"] and not report["failed"] and not report["refused"]
    files = _manifest(vol)["files"]
    assert _saved_sweeps(files) == rels[2:] and set(others) <= set(files)
    assert report["warning"] == ("The saved copy leaves out 2 of 4 stored sweeps (0.4 MiB), the oldest, because it keeps "
                                 "at most 1 MiB of sweeps, within its storage cap.")
    for rel in rels[1:3]:
        (local / rel).unlink()
    report = _save(local, vol, cap=64 << 20)
    assert report["changed"] and report["warning"] is None
    assert _saved_sweeps(_manifest(vol)["files"]) == [rels[0], rels[3]]


def test_sweeps_take_only_free_room_so_they_never_stop_a_save(tmp_path, monkeypatch):
    monkeypatch.setattr(persist, "MAX_CAP_MB", 2)                   # past this, essentials refuse the whole save
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/gemm.json", 900 << 10)
    rels = _sweeps(local, 3 << 20, 100 << 10, 100 << 10)
    report = _save(local, vol, cap=1 << 20)
    assert report["changed"] and not report["refused"] and report["bytes"] <= 1 << 20
    assert _saved_sweeps(_manifest(vol)["files"]) == rels[2:]
    assert "% of the 1 MiB cap. The saved copy leaves out 2 of 3 stored sweeps (3.1 MiB)" in report["warning"]
    put(local, "data/more.json", 300 << 10)
    report = _save(local, vol, cap=1 << 20)
    assert report["changed"] and not report["refused"]
    files = _manifest(vol)["files"]
    assert _saved_sweeps(files) == [] and {"data/gemm.json", "data/more.json"} <= set(files)
    assert "over the 1 MiB cap. The saved copy leaves out 3 of 3 stored sweeps" in report["warning"]


def test_a_huge_file_beside_a_source_never_stops_the_save_of_the_rest(tmp_path, monkeypatch):
    monkeypatch.setattr(persist, "MAX_CAP_MB", 3)                   # past this, essentials refuse the whole save
    monkeypatch.setattr(persist, "LARGE_FILE_MB", 1)
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    for rel, size in (("work/k/k.cu", 10), ("work/k/table.bin", 1200 << 10), ("work/k/dump.bin", 5 << 20)):
        put(local, rel, size)
    report = _save(local, vol, cap=2 << 20)
    files = _manifest(vol)["files"]
    assert report["changed"] and not report["refused"]
    assert {"work/k/k.cu", "work/k/table.bin"} <= set(files) and "work/k/dump.bin" not in files
    assert "leaves out 1 large file(s) beside a source (5 MiB)" in report["warning"]
    (local / "work/k/dump.bin").unlink()
    _save(local, vol, cap=2 << 20)
    assert "large file" not in (_save(local, vol, cap=2 << 20)["warning"] or "")


@pytest.mark.parametrize("rel", ["data/projects/demo.json", "work/plan_headers/weights.h", "work/k/tree/table.bin",
                                 "work/k/k.cubin", "work/k/k.ptx", "work/k/big.cu"])
def test_a_large_file_that_a_rule_names_is_saved_over_the_cap(tmp_path, monkeypatch, rel):
    monkeypatch.setattr(persist, "LARGE_FILE_MB", 1)
    _state(tmp_path)
    put(tmp_path, rel, 1200 << 10)
    put(tmp_path, "work/k/dump.bin", 1200 << 10)
    selection = persist.select(str(tmp_path), "essentials", 1 << 20)
    assert rel in selection["keep"] and "work/k/dump.bin" not in selection["keep"]


def test_a_file_that_is_left_out_changes_the_signature(tmp_path, monkeypatch):
    """The periodic look compares it, and else nobody would hear of the file before the next edit."""
    monkeypatch.setattr(persist, "LARGE_FILE_MB", 1)
    _state(tmp_path)
    put(tmp_path, "work/k/k.cu", 10)
    before = persist.signature(str(tmp_path), "essentials", 1 << 20)
    put(tmp_path, "work/k/dump.bin", 1200 << 10)
    after = persist.signature(str(tmp_path), "essentials", 1 << 20)
    assert after != before
    put(tmp_path, "work/k/dump.bin", 5 << 20)
    assert "(5 MiB)" in persist.select(str(tmp_path), "essentials", 1 << 20)["left_out"]
    assert persist.signature(str(tmp_path), "essentials", 1 << 20) == after, "each look at a growing file would save all"


def test_a_sweep_that_is_renamed_during_a_save_is_not_missing(tmp_path, monkeypatch):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    old, = _sweeps(local, 10)
    new = "work/k/sweeps/sw_ffffffffffffffff.json"
    copy = persist._mirror_file

    def renamed(rel, **kw):
        if rel == old and (local / old).exists():
            os.rename(local / old, local / new)
        return copy(rel, **kw)
    monkeypatch.setattr(persist, "_mirror_file", renamed)
    report = persist.mirror(str(local), str(vol), "essentials", 16 << 20, rounds=persist.ROUNDS)
    assert report["changed"] and report["source_retries"] == 1
    assert _saved_sweeps(_manifest(vol)["files"]) == [new]


def test_full_mode_saves_sweeps_past_their_limit_as_history(tmp_path, monkeypatch):
    monkeypatch.setattr(persist, "SWEEPS_CAP_MB", 1)
    local = tmp_path / "l"
    _state(local)
    rels = _sweeps(local, 400 << 10, 400 << 10, 400 << 10)
    put(local, "data/ktime/newest.json", 300 << 10)
    selection = persist.select(str(local), "full", 16 << 20)
    assert _saved_sweeps(selection["keep"]) == rels and selection["warning"] is None and not selection["evicted"]
    # a cap with room for two sweeps gives it to them before it gives any to newer history
    selection = persist.select(str(local), "full", 1 << 20)
    assert _saved_sweeps(selection["keep"]) == rels[1:]
    assert selection["evicted"] == ["data/ktime/newest.json", rels[0]]
    assert "leaves out 1 of 3 stored sweeps" in selection["warning"]


# What a save does with each kind of item, so a new kind (items.KINDS) needs a decision here.
ITEM_KINDS = {"version": "essential", "event": "essential", "run": "essential", "runnote": "essential",
              "vnote": "essential", "verification": "essential", "memokey": "essential", "thinned": "essential",
              "payload": "essential",                     # a run's bulk roles are history (run_payloads.FILE_ROLES)
              "capture": "history", "compare": "history", "failed": "history"}
# And with a record in each folder that the serve makes in a kernel's folder.
KERNEL_FOLDERS = {"plans": "essential", "compileiq": "essential", "sweeps": "sweep", "runs": "skip",
                  "scan": "history", "ctadvisor": "history", "inlinesass": "history", "textedits": "history",
                  "kboxresched": "history"}


def test_every_kind_of_item_has_a_decision():
    assert set(ITEM_KINDS) == items.KINDS, "decide whether a hosted studio saves the new kind (persist.py:item_class)"
    assert {kind: persist.item_class(kind, {"kind": kind, "meta": {}}) for kind in ITEM_KINDS} == ITEM_KINDS


@pytest.mark.tree_scan
def test_every_folder_the_serve_makes_for_a_kernel_has_a_decision():
    """serve/validate.py:_artifact_subdir makes them, so its callers name them all, by a string or by a constant. The
    folders that other code makes (ir, launches, trace, crossval) aren't in this list, and only test_classify has them."""
    import ast
    named, constants = [], {}
    for path in (Path(items.__file__).parent.parent / "serve").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in tree.body:
            if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant):
                for target in node.targets:
                    constants.setdefault(getattr(target, "id", None), set()).add(node.value.value)
        named += [node.args[2] for node in ast.walk(tree)
                  if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "_artifact_subdir"]
    folders = set().union(*({arg.value} if isinstance(arg, ast.Constant) else constants[arg.id] for arg in named))
    assert folders == set(KERNEL_FOLDERS), "decide whether a hosted studio saves the new folder (persist.py:classify)"
    assert {name: persist.classify(f"work/k/{name}/x.json") for name in folders} == KERNEL_FOLDERS


def test_the_rules_name_the_files_as_their_writers_do():
    from lineinfo_split import import_artifact, posted_tree
    from lineinfo_split.serve import (buildmemo, compile_cost, compileiq_ops, inline_sass_build, split_refine,
                                      sweep_ops)
    from lineinfo_split.serve.run import kernel_source
    assert persist.WORK_REBUILT_NAMES == {buildmemo.MEMO_FILE, kernel_source.FACTS_FILE, compile_cost.FILE,
                                          split_refine.STATUS_FILE, split_refine.STOP_FILE}
    assert persist.classify(inline_sass_build.inline_sass_staged_path("work", "k")) == "history"
    assert f"work/{compileiq_ops.LEDGER_FILE}" == CAMPAIGNS
    assert {f"work/k/sweeps/{sweep_ops.CAP_MARKER}", f"work/k/{posted_tree.SAVED_FILE}",
            f"work/k/{import_artifact.IR_DIR}/0.nvvm"} <= set(AUTHORED)


def test_a_save_stops_between_files_and_the_next_one_goes_on(tmp_path, monkeypatch):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/prior.json", 3)
    _save(local, vol)
    before = _bytes(vol)
    for i in range(10):
        put(local, f"data/new/{i}.json", 10)
    copied, phases = [], []
    original = persist._copy
    def copy(source, target, mtime):
        original(source, target, mtime)
        copied.append(source)
    monkeypatch.setattr(persist, "_copy", copy)
    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20,
                            should_stop=lambda: "shutdown began" if len(copied) >= 3 else None,
                            progress=phases.append)
    assert len(copied) == 3 and report["stopped"] and not report["changed"]
    assert phases and _bytes(vol) == before and not list(tmp_path.glob("v.candidate-*"))
    report = _save(local, vol)
    assert report["changed"] and not report.get("stopped")
    assert all((vol / f"data/new/{i}.json").read_bytes() == b"x"*10 for i in range(10))


# ---- the item store's layout (docs/design/ITEM_STORE.md 8) ----

NONCE = "0" * 32


@pytest.mark.parametrize("rel,kind", [
    (f"data/items/run/rn_a@{NONCE}/item.json", "item"), (f"data/items/run/rn_a@{NONCE}/x.lock", "item"),
    (f"data/items/capture/c@{NONCE}/sub/build_memo.json", "item"), ("data/items/run/rn_a/item.json", "skip"),
    ("data/items/.stage/run.x/item.json", "skip"), ("data/items/.trash/run.y/f", "skip"),
    ("data/items/.lock", "skip"), ("data/heads/.lock", "skip"), ("data/.views/rindex.lock", "skip"),
    ("data/heads/k/current.json", "skip"), ("data/heads/k/life.json", "skip"),
    ("data/format.json", "essential"),
    (f"data/items/version/v@{NONCE}/__pycache__/x.pyc", "item")]
    # Native heads travel in snapshot metadata, including the carried tutorial record.
    # Saving an old rendered view would retain stale workspace references.
    + [(f"data/{v[0]}", "skip") for v in sorted(views.VIEWS.values())])
def test_an_item_file_is_classed_with_its_item_and_the_stores_scratch_is_never_saved(rel, kind):
    assert persist.classify(rel) == kind


def _state(root):
    d = str(root / "data")
    items.prepare(d)
    items.ensure_work_layout(str(root / "work"))
    return d


def test_an_item_is_saved_whole_by_its_kind_and_role(tmp_path):
    local, vol = tmp_path / "l", tmp_path / "v"
    data = _state(local)
    _publish(data, "run", "rn_a", {}, {"a.lock": b"l", "sub/build_memo.json": b"m"})
    _publish(data, "capture", "c_t", {}, {"trace.json": b"t"})
    _publish(data, "run", "rn_h5", {}, {"run.h5": b"h"*50}, role="payload")
    _publish(data, "payload", "rn_a.bench.1", {"role": "bench"}, {"rows.json": b"[]"}, owner=("run", "rn_a"))
    _publish(data, "payload", "rn_a.power_raw.1", {"role": "power_raw"}, {"p.bin": b"p"}, owner=("run", "rn_a"))
    # An essential child forces its historical owner and that owner's comparison
    # dependencies into the same complete snapshot, even in essentials mode.
    _publish(data, "capture", "dependency", {}, {"dependency.bin": b"d"})
    _publish(data, "compare", "comparison", {"refs": [{"kind": "capture", "id": "dependency"}]})
    _publish(data, "payload", "bench_dependency", {"role": "bench"}, {"bench.bin": b"b"},
             owner=("compare", "comparison"))
    _publish(data, "failed", "f_1", {})
    essential = {("run", "rn_a"), ("payload", "rn_a.bench.1"), ("capture", "dependency"),
                 ("compare", "comparison"), ("payload", "bench_dependency")}
    _save(local, vol)
    documents = _manifest(vol)["metadata"]["items"]
    assert {(row["document"]["kind"], row["document"]["id"]) for row in documents} == essential
    for row in documents:
        document = row["document"]
        for filename in document["files"]:
            relative = f'data/items/{document["kind"]}/{row["name"]}/{filename}'
            assert (vol / relative).read_bytes() == Path(items.path(data, document["kind"], document["id"], filename)).read_bytes()
    cost = _stamp_charge(local) + sum(items.logical_size(items.get(data, kind, iid)) for kind, iid in essential)
    newest = items.logical_size(items.get(data, "failed", "f_1"))
    selection = persist.select(str(local), "full", cost + newest)
    assert {(row["document"]["kind"], row["document"]["id"]) for row in selection["metadata"]["items"]} == essential | {("failed", "f_1")}
    assert selection["bytes"] == cost + newest and selection["evicted"]


@pytest.mark.parametrize("code", [errno.EPERM, errno.EOPNOTSUPP, errno.EXDEV, errno.ENOSYS])
def test_volume_without_links_saves_twice_and_restores_the_last_metadata(tmp_path, monkeypatch, code):
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "b"
    data = _state(local)
    _publish(data, "version", "v_first", {}, {"src.cu": b"first"})
    assert _save(local, vol)["changed"]
    _publish(data, "version", "v_second", {}, {"src.cu": b"second"}, kernel="other")
    attempts = []

    def unsupported(src, dest, **kwargs):
        attempts.append(src)
        raise OSError(code, os.strerror(code))

    with monkeypatch.context() as patch:
        patch.setattr(persist.os, "link", unsupported)
        report = _save(local, vol)
        assert report["changed"] and not report["failed"]
        assert not _save(local, vol)["changed"]
    assert len(attempts) == 1
    persist.restore(str(vol), str(back))
    for version in ("first", "second"):
        file = items.path(str(back / "data"), "version", "v_" + version, "src.cu")
        assert Path(file).read_bytes() == version.encode()


def test_volume_link_io_failure_leaves_last_snapshot_readable(tmp_path, monkeypatch):
    local, vol = tmp_path / "l", tmp_path / "v"
    _state(local)
    put(local, "data/example.json", 5)
    assert _save(local, vol)["changed"]
    original = _bytes(vol)
    put(local, "data/second.json", 7)

    def failed(*args, **kwargs):
        raise OSError(errno.EIO, "device error")

    monkeypatch.setattr(persist.os, "link", failed)
    report = _save(local, vol)
    assert report["failed"] and not report["changed"]
    assert _bytes(vol) == original


@pytest.mark.parametrize("links", [True, False])
def test_a_kernel_deleted_here_leaves_the_volume_even_while_saving_is_off(tmp_path, monkeypatch, links):
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "b"
    data = _state(local)
    for kernel in ("gone", "kept"):
        _publish(data, "version", f"v_{kernel}", {}, {"cubin": kernel.encode()}, kernel=kernel)
        _publish(data, "run", f"rn_{kernel}", {}, kernel=kernel)
        _publish(data, "runnote", f"rv_{kernel}", {}, owner=("run", f"rn_{kernel}"), kernel=kernel)
        with items.heads.update(data, kernel, "current") as head:
            head["version"] = f"v_{kernel}"
        put(local, f"work/{kernel}/{kernel}.cu", 10)
    _save(local, vol)
    items.retire_kernels(data, ["gone"], paths=[str(local / "work/gone")])
    if not links:
        def unsupported(*args, **kwargs):
            raise OSError(errno.EPERM, "Volume has no hard links")

        monkeypatch.setattr(persist.os, "link", unsupported)
    report = persist.mirror(str(local), str(vol), "off", 1 << 20)
    assert report["changed"] and report["removed_saved_kernels"] == ["gone"]
    persist.finish_save(str(vol))
    persist.restore(str(vol), str(back))
    metadata = items.export_metadata(str(back / "data"))
    assert metadata["kernels"] == ["kept"]
    assert all(row["document"].get("kernel") != "gone" for row in metadata["items"])
    assert items.heads.read(str(back / "data"), "kept", "current") == {"version": "v_kept"}
    assert items.get(str(back / "data"), "runnote", "rv_gone") is None
    assert Path(items.path(str(back / "data"), "version", "v_kept", "cubin")).read_bytes() == b"kept"
    assert not (back / "work/gone").exists() and (back / "work/kept/kept.cu").exists()


def test_a_store_is_fresh_until_it_is_stamped_and_an_emptied_one_is_never_fresh_again(tmp_path):
    local = tmp_path / "l"
    put(local, "data/settings.json", 10)
    put(local, "data/.views/rindex.lock", 0)
    assert persist.fresh(str(local))
    data = _state(local)
    assert not persist.fresh(str(local))
    _publish(data, "version", "v_k", {}, {"cubin": b"c"})
    items.retire_kernels(data, ["k"])
    assert not persist.fresh(str(local))


@pytest.mark.parametrize("old", ["store", "old_db", "stamp"])
def test_an_unsupported_older_mirror_refuses_start_without_moving_its_source(tmp_path, old):
    vol, fresh = tmp_path / "kscope", tmp_path / "f"
    put(vol, "data/gemm.json", 10)
    put(vol, "work/gemm/gemm.cu", 10)
    if old == "store":
        put(vol, "data/store/graph.sqlite", 10)
    elif old == "old_db":
        put(vol, "data/store/old.db", 10)
    else:
        (vol / "data/format.json").write_text('{"layout":"kscope-items@0"}')
    before = _bytes(vol)
    with pytest.raises(items.ItemError) as refused:
        persist.restore(str(vol), str(fresh))
    assert refused.value.code == "bootstrap_destination"
    assert _bytes(vol) == before and not (fresh / "data").exists()
    assert not list(tmp_path.glob("kscope.before-*"))


def test_no_removal_from_the_volume_follows_a_lost_lease(tmp_path):
    for mode in ("off", "essentials"):
        local, vol = tmp_path / mode / "l", tmp_path / mode / "v"
        data = _state(local)
        _publish(data, "run", "run", {}, {"payload": b"private"})
        put(local, "work/k/k.cu", 10)
        _save(local, vol)
        before = _bytes(vol)
        items.retire_kernels(data, ["k"], paths=[str(local / "work/k")])
        report = persist.mirror(str(local), str(vol), mode, 1 << 20, still_mine=lambda: False)
        assert report["lease_stop"] and not report["changed"] and _bytes(vol) == before
        assert not list(vol.parent.glob("v.candidate-*"))


def test_an_item_is_saved_and_restored_with_every_file_whatever_its_name(tmp_path):
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "b"
    data = _state(local)
    _publish(data, "version", "v_a", {}, {"__pycache__/needed.bin": b"n", "k.cubin": b"c"})
    put(local, "work/k/__pycache__/m.pyc", 4)
    _save(local, vol)
    persist.restore(str(vol), str(back))
    assert Path(items.path(str(back / "data"), "version", "v_a", "__pycache__/needed.bin")).read_bytes() == b"n"
    assert not (vol / "work/k/__pycache__").exists()


def test_a_star_and_an_undo_move_survive_a_volume_save(tmp_path):
    from lineinfo_split import versions
    from lineinfo_split.serve import bookmarks, undo_list
    from types import SimpleNamespace
    local, vol, back = (tmp_path / name for name in ("l", "v", "b"))
    data = _state(local)
    items.heads.claim(data, "k")
    artifact = {"schema": "lineinfo-split/artifact@1", "kernel": "k", "arch": "sm_89", "parts": [], "functions": {},
                "orig_source": "__global__ void k(){}"}
    vid = versions.snapshot_version(data, artifact, artifact_file="k.json")["id"]
    who = "human:a"
    def config(root):
        return SimpleNamespace(workdir=str(root / "work"), data_dir=str(root / "data"))
    def kept(root):
        return ([mark["state"] for mark in bookmarks.read(str(root / "data"), who, "k")],
                [entry["state"] for entry in undo_list.read(config(root), who, "k")["entries"]])
    assert bookmarks.star_before_reset(data, who, "k", vid)
    assert undo_list.after_op(config(local), who, "recompile", {"name": "k"}, {"ok": True, "version_id": vid}, None)
    assert kept(local) == ([vid], [vid])
    _save(local, vol)
    persist.restore(str(vol), str(back))
    assert kept(local) == kept(back)


def test_the_reference_a_source_states_survives_a_volume_save(tmp_path):
    """A build under a hand pin records the twin it built (KernelScope serve/ref_blocks_build.py:stated_twin), so a
    restored studio still names that twin beside the pin, and a clear of the pin falls back to it. Once
    the record was history, so an essentials save dropped it and the restored studio named no twin."""
    from lineinfo_split import versions
    from lineinfo_split.serve import ref_blocks_build
    from types import SimpleNamespace
    local, vol, back = (tmp_path / name for name in ("l", "v", "b"))
    data = _state(local)
    def snap(kernel, source):
        items.heads.claim(data, kernel)
        artifact = {"schema": "lineinfo-split/artifact@1", "kernel": kernel, "arch": "sm_89", "parts": [],
                    "functions": {}, "orig_source": source}
        (local / f"data/{kernel}.json").write_text(json.dumps(artifact))
        return versions.snapshot_version(data, artifact, artifact_file=f"{kernel}.json")["id"]
    def stated(root):
        found = ref_blocks_build.stated_twin(SimpleNamespace(workdir=str(root / "work"), data_dir=str(root / "data")), "k")
        return found and (found[0]["built"], found[0]["version"])
    built = snap("k", "__global__ void k(){ __ref__ {} else {} }")
    twin = snap("k__ref", "__global__ void k(){}")
    # the record the twin's build writes under its pin lock (ref_blocks_build.py:_note_stated)
    (local / "work/k").mkdir(parents=True, exist_ok=True)
    (local / "work/k/.twin-stated.json").write_text(json.dumps({"built": built, "version": twin}))
    assert stated(local) == (built, twin)
    report = _save(local, vol)
    assert report["changed"] and not report["failed"], report
    persist.restore(str(vol), str(back))
    assert stated(back) == (built, twin)


@pytest.mark.parametrize("mode", ["off", "refused"])
def test_a_delete_carries_drafts_priors_and_proof_sidecars_even_without_saving(tmp_path, monkeypatch, mode):
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "b"
    data = _state(local)
    for kernel in ("gone", "kept"):
        items.heads.claim(data, kernel)
        put(local, f"data/{kernel}.json", 7)
        put(local, f"work/{kernel}/{kernel}.cu", 7)
    authored = ("data/gone.json", "data/gone.fast.json", "data/drafts/gone/human.json",
                "data/tutorials_prior/gone/source.cu", "work/gone/gone.cu")
    for relative in authored:
        put(local, relative, 7)
    for relative in ("data/.proof/gone.json.json", "data/.proof/gone.fast.json.json"):
        put(local, relative, 7)
    _save(local, vol)
    items.retire_kernels(data, ["gone"], paths=[str(local / path) for path in authored])
    if mode == "refused":
        monkeypatch.setattr(persist, "MAX_CAP_MB", 0)
    report = persist.mirror(str(local), str(vol), "off" if mode == "off" else "essentials", 1 << 20)
    assert report["changed"] and not report["failed"]
    persist.finish_save(str(vol))
    persist.restore(str(vol), str(back))
    assert all(not (back / relative).exists() for relative in authored)
    assert not (back / "data/.proof").exists()
    assert (back / "data/kept.json").read_bytes() == b"x"*7


@pytest.mark.parametrize("damage", ["io", "json"])
def test_unreadable_stamps_are_never_retired_as_foreign_mirrors(tmp_path, monkeypatch, damage):
    import builtins
    import errno
    volume, fresh = tmp_path / "kscope", tmp_path / "fresh"
    put(volume, "data/gemm.json", 10)
    stamp = volume / "data/format.json"
    stamp.write_text(json.dumps({"layout": items.LAYOUT}))
    before = _bytes(volume)
    if damage == "json":
        stamp.write_text("{")
        before = _bytes(volume)
        with pytest.raises(ValueError):
            persist.restore(str(volume), str(fresh))
        assert stamp.read_text() == "{"
    else:
        original, calls = builtins.open, []
        def opened(path, *args, **kwargs):
            if os.fspath(path) == str(stamp):
                calls.append(path)
                raise OSError(errno.EIO, "transient I/O")
            return original(path, *args, **kwargs)
        monkeypatch.setattr(builtins, "open", opened)
        with pytest.raises(OSError):
            persist.restore(str(volume), str(fresh))
        assert len(calls) == 3
    assert _bytes(volume) == before and stamp.exists() and not (fresh / "data").exists()
    assert not list(tmp_path.glob("kscope.before-*"))


def test_a_transient_stamp_read_is_retried_before_layout_classification(tmp_path, monkeypatch):
    import builtins
    import errno
    volume, fresh = tmp_path / "kscope", tmp_path / "fresh"
    put(volume, "data/gemm.json", 10)
    stamp = volume / "data/format.json"
    stamp.write_text('{"layout":"kscope-items@0"}')
    before = _bytes(volume)
    original, calls = builtins.open, []
    def opened(path, *args, **kwargs):
        if os.fspath(path) == str(stamp):
            calls.append(path)
            if len(calls) == 1:
                raise OSError(errno.EMFILE, "temporarily full")
        return original(path, *args, **kwargs)
    monkeypatch.setattr(builtins, "open", opened)
    with pytest.raises(items.ItemError) as refused:
        persist.restore(str(volume), str(fresh))
    assert refused.value.code == "bootstrap_destination"
    assert len(calls) == 2 and _bytes(volume) == before
    assert not (fresh / "data").exists() and not list(tmp_path.glob("kscope.before-*"))


def test_a_transient_local_item_read_cannot_erase_its_saved_owner(tmp_path, monkeypatch):
    local, vol = tmp_path / "l", tmp_path / "v"
    data = _state(local)
    _publish(data, "version", "v_only", {}, {"source.cu": b"private"})
    _save(local, vol)
    before = _bytes(vol)
    def unreadable(*_args, **_kwargs):
        raise OSError(5, "temporary native authority I/O")
    monkeypatch.setattr(items.database, "snapshot", unreadable)
    with pytest.raises(OSError):
        persist.carry_deletes(str(local), str(vol))
    assert _bytes(vol) == before


def test_a_valid_item_mirror_restores_its_work_pair_with_the_work_layout_stamp(tmp_path):
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "b"
    _state(local)
    put(local, "work/k/source.cu", 7)
    _save(local, vol)
    persist.restore(str(vol), str(back))
    items.ensure_work_layout(str(back / "work"))
    assert (back / "work/k/source.cu").read_bytes() == b"x"*7


@pytest.mark.parametrize("mode", ["off", "refused"])
def test_a_carried_delete_redacts_shared_saved_records_without_saving_other_changes(tmp_path, monkeypatch, mode):
    from lineinfo_split import catalog_heads, tutorial_bundle, versions
    from lineinfo_split.serve import kernel_delete
    from types import SimpleNamespace
    local, vol, back = tmp_path / "l", tmp_path / "v", tmp_path / "b"
    data = _state(local)
    sources = {}
    for kernel in ("gone", "kept"):
        items.heads.claim(data, kernel)
        source = local / f"work/{kernel}/{kernel}.cu"
        source.parent.mkdir(parents=True)
        source.write_text(f"__global__ void {kernel}(){{}}")
        sources[kernel] = str(source)
        artifact = {"schema": "lineinfo-split/artifact@1", "kernel": kernel, "arch": "sm_89",
                    "orig_source": source.read_text(), "parts": [], "functions": {}, "compiled": False}
        (local / f"data/{kernel}.json").write_text(json.dumps(artifact))
        versions.snapshot_version(data, artifact, artifact_file=f"{kernel}.json")
        catalog_heads.put_picker_row(data, {"kernel": kernel, "file": f"{kernel}.json"})
    settings = local / "data/settings.json"
    settings.write_text(json.dumps({"retention": {"targets": {"gone": {"keep": 1}, "kept": {"keep": 2}}}}))
    tutorial_bundle.write_offered(data, {"schema": "tutorial-offered@1", "names": ["gone", "kept"],
        "installed": ["gone", "kept"], "upgraded": {"gone": {"private": "old version"}}})
    campaigns = local / "work/compileiq_campaigns.json"
    campaigns.write_text(json.dumps({"schema": "lineinfo-split/compileiq-campaigns@1", "campaigns": {
        "a": {"subject": {"name": "gone"}}, "b": {"subject": {"name": "kept"}}}}))
    events = local / "data/import_events.jsonl"
    events.write_text('{"seq":1,"name":"kept"}\n{"seq":2,"name":"gone"}\n')
    _save(local, vol, "full")
    config = SimpleNamespace(workdir=str(local / "work"), data_dir=data, arch="sm_89",
                             gpu_type=None, sources=sources, cubins={})
    kernel_delete.delete(config, kernel_delete.resolve(config, "gone"))
    assert "gone" not in json.loads(settings.read_text())["retention"]["targets"]
    assert tutorial_bundle.read_offered(data)["installed"] == ["kept"]
    # Only deletion, not this unrelated edit, may cross an off/refused boundary.
    settings.write_text('{"retention":{"targets":{"kept":{"keep":99}}}}')
    if mode == "refused":
        monkeypatch.setattr(persist, "MAX_CAP_MB", 0)
    report = persist.mirror(str(local), str(vol), "off" if mode == "off" else "essentials", 1 << 20)
    assert report["changed"] and not report["failed"], report
    persist.finish_save(str(vol))
    persist.restore(str(vol), str(back))
    assert json.loads((back / "data/settings.json").read_text()) == {"retention": {"targets": {"kept": {"keep": 2}}}}
    offered = tutorial_bundle.read_offered(str(back / "data"))
    assert offered["names"] == ["gone", "kept"] and offered["installed"] == ["kept"]
    assert "gone" not in offered.get("upgraded", {})
    assert json.loads((back / "work/compileiq_campaigns.json").read_text())["campaigns"] == {"b": {"subject": {"name": "kept"}}}
    assert [json.loads(line) for line in (back / "data/import_events.jsonl").read_text().splitlines()] == [
        {"seq": 1, "name": "kept"}, {"kind": "cursor", "seq": 2}]


@pytest.mark.parametrize("during", ["selection", "copy", "unchanged_head", "delete", "alias"])
def test_a_concurrent_publication_never_saves_a_head_ahead_of_its_items(tmp_path, monkeypatch, during):
    import threading
    local, vol = tmp_path / "l", tmp_path / "v"
    data = _state(local)
    def current(vid):
        with items.heads.update(data, "k", "current") as head:
            head.clear()
            if vid is not None:
                head["version"] = vid
    def publish(vid):
        _publish(data, "version", vid, {}, {"cubin": vid.encode()*1024})
        current(vid)
    publish("v_0")
    _save(local, vol)
    before = _bytes(vol)
    if during != "unchanged_head":
        publish("v_1")
    put(local, "work/k/source.cu", 128)
    threads, finished, errors, observations = [], [], [], []
    original_promote, original_walk = persist._promote, persist._walk
    def observe():
        manifest = _manifest(vol)
        documents = {(row["document"]["kind"], row["document"]["id"]): row for row in manifest["metadata"]["items"]}
        for head in manifest["metadata"]["heads"]:
            vid = head["document"].get("version")
            if vid is not None:
                row = documents[("version", vid)]
                payload = vol / f'data/items/version/{row["name"]}/cubin'
                assert payload.read_bytes() == vid.encode()*1024
        observations.append(True)
    def promoted(candidate, target, proven=False):
        original_promote(candidate, target, proven)
        observe()
    monkeypatch.setattr(persist, "_promote", promoted)
    def mutate():
        try:
            if during == "delete":
                current(None)
                items.remove(data, [("version", "v_1")], cascade=False)
            elif during == "alias":
                with items.heads.update(data, "k", "current") as head:
                    head["alias"] = "new name"
            else:
                publish("v_2")
            finished.append(True)
        except BaseException as exc:
            errors.append(exc)
    def trigger():
        if not threads:
            thread = threading.Thread(target=mutate)
            threads.append(thread)
            thread.start()
            thread.join(60)               # it ends at once unless the save blocks it
    walks = []
    def walked(root):
        walks.append(1)
        for relative, path in original_walk(root):
            yield relative, path
            # the first walk only notes which files are there
            if during == "selection" and relative == "work/k/source.cu" and len(walks) == 2:
                trigger()
    monkeypatch.setattr(persist, "_walk", walked)
    def progress(_phase):
        if during != "selection":
            trigger()
    report = persist.mirror(str(local), str(vol), "essentials", 1 << 20, progress=progress)
    completed_while_copying = bool(finished)
    for thread in threads:
        thread.join(5)
    assert threads and completed_while_copying and not errors
    assert report["failed"] and report["snapshot_retry"]
    if during == "delete":
        persist.finish_save(str(vol))
        assert all(row["document"]["id"] != "v_1" for row in _manifest(vol)["metadata"]["items"])
    else:
        assert not report["changed"] and _bytes(vol) == before
    retry = _save(local, vol)
    assert not retry["failed"] and observations
    observe()
    heads = [head for head in _manifest(vol)["metadata"]["heads"] if head["kernel"] == "k" and head["name"] == "current"]
    if during == "delete":
        assert not heads or heads[0]["document"] == {}
    else:
        assert heads[0]["document"]["version"] == ("v_1" if during == "alias" else "v_2")
        if during == "alias":
            assert heads[0]["document"]["alias"] == "new name"


def _plain_version(local):
    """A version stored plain, as builds published it before the gzip encoding, and a note it
    owns. -> (data dir, version id, artifact document)."""
    from lineinfo_split import versions
    from lineinfo_split.versions import version_descriptor
    data = str(local / "data")
    items.prepare(data)
    items.ensure_work_layout(str(local / "work"))
    items.heads.claim(data, "left")
    art = {"schema": "lineinfo-split/artifact@1", "kernel": "f", "arch": "sm_90a", "compiled": True,
           "orig_source": "__global__ void f() {}\n" * 200, "functions": {}, "parts": []}
    desc = version_descriptor(art, artifact_file="left.json")
    iid = desc["id"]
    desc["resources"] = {"original_artifact": "left.json", "artifact": items.ref("version", iid, "artifact.json")}
    items.publish(data, "version", iid, desc, {"artifact.json": json.dumps(art).encode()}, kernel="left")
    versions.set_aliases(data, {"left.json": iid, "current:left": iid})
    items.publish(data, "vnote", iid + ".note", {"note": "history"}, kernel="left", owner=("version", iid))
    return data, iid, art


def _moved(data, kind, iid):
    """The same item under a new publication name, as a newer serve's re-encode leaves it: the
    same document, id and publication time in a copy of its directory."""
    import shutil
    import uuid
    old = items.publication_name(data, kind, iid)
    new = iid + "@" + uuid.uuid4().hex
    shutil.copytree(os.path.join(data, "items", kind, old), os.path.join(data, "items", kind, new))
    with items.writing(data, destructive=True) as db:
        db.execute("UPDATE pubs SET name=? WHERE kind=? AND iid=?", (new, kind, iid))


@pytest.mark.parametrize("sync", ["off", "failed_save"])
def test_an_item_moved_to_a_new_publication_name_is_no_delete(tmp_path, monkeypatch, sync):
    """A sync that carries deletes keeps an item whose id and publication time are still live
    under another publication name, and its children with it."""
    import errno
    from lineinfo_split import versions
    local, volume = tmp_path / "local", tmp_path / "volume"
    data, iid, art = _plain_version(local)
    assert not _save(local, volume)["failed"]
    _moved(data, "version", iid)
    if sync == "failed_save":
        # a save that fails falls back to carrying deletes only
        def full(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on the saved volume")
        with monkeypatch.context() as patch:
            patch.setattr(persist, "_copy", full)
            report = persist.mirror(str(local), str(volume), "essentials", 1 << 20)
        assert report["failed"], report
        if report["changed"]:
            persist.finish_save(str(volume))
    else:
        assert not _save(local, volume, sync)["failed"]
    restored = tmp_path / "restored"
    persist.restore(str(volume), str(restored))
    got = versions.resolve_snapshot(str(restored / "data"), iid, kernel="left", require_cubin=False)[1]
    assert got == art, "the sync deleted the moved version from the saved copy"
    assert items.get(str(restored / "data"), "vnote", iid + ".note") is not None


def test_a_real_delete_still_reaches_the_saved_copy(tmp_path):
    local, volume = tmp_path / "local", tmp_path / "volume"
    data, iid, _art = _plain_version(local)
    assert not _save(local, volume)["failed"]
    _moved(data, "version", iid)
    items.remove(data, [("version", iid)])
    assert _save(local, volume, "off")["changed"]
    restored = tmp_path / "restored"
    persist.restore(str(volume), str(restored))
    assert items.get(str(restored / "data"), "version", iid) is None
    assert items.get(str(restored / "data"), "vnote", iid + ".note") is None


def test_a_replaced_item_keeps_its_saved_form_until_the_new_one_is_saved(tmp_path):
    """With saving off, the old text of a rewritten note is the only saved one. A save then replaces it."""
    local, volume = tmp_path / "local", tmp_path / "volume"
    data, iid, _art = _plain_version(local)
    assert not _save(local, volume)["failed"]
    old = items.get(data, "vnote", iid + ".note")["meta"]
    items.publish(data, "vnote", iid + ".note", {"note": "rewritten"}, kernel="left", owner=("version", iid),
                  replace=True)
    assert not _save(local, volume, "off")["changed"]
    persist.restore(str(volume), str(tmp_path / "restored"))
    assert items.get(str(tmp_path / "restored/data"), "vnote", iid + ".note")["meta"] == old
    assert _save(local, volume)["changed"]
    persist.restore(str(volume), str(tmp_path / "later"))
    assert items.get(str(tmp_path / "later/data"), "vnote", iid + ".note")["meta"] == {"note": "rewritten"}


@pytest.mark.parametrize("sync", ["off", "failed_save", "essentials"])
def test_a_reencoded_version_and_its_children_survive_the_next_sync_and_a_restore(tmp_path, monkeypatch, sync):
    """A re-encode moves a version to a new publication name and keeps its id (ITEM_STORE.md
    section 3); a sync must not read that as a delete of the version and its children."""
    import errno
    from lineinfo_split import versions
    local, volume = tmp_path / "local", tmp_path / "volume"
    data, iid, art = _plain_version(local)
    assert not _save(local, volume)["failed"]
    assert items.reencode(data, "version", iid, {"artifact.json"})
    if sync == "failed_save":
        # a save that fails falls back to carrying deletes only
        def full(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on the saved volume")
        with monkeypatch.context() as patch:
            patch.setattr(persist, "_copy", full)
            report = persist.mirror(str(local), str(volume), "essentials", 1 << 20)
        assert report["failed"], report
        if report["changed"]:
            persist.finish_save(str(volume))
    else:
        assert not _save(local, volume, sync)["failed"]
    restored = tmp_path / "restored"
    persist.restore(str(volume), str(restored))
    got = versions.resolve_snapshot(str(restored / "data"), iid, kernel="left", require_cubin=False)[1]
    assert got == art, "the sync deleted the re-encoded version from the saved copy"
    assert items.get(str(restored / "data"), "vnote", iid + ".note") is not None

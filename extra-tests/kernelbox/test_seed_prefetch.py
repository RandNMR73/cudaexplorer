"""Overlap cold weight files without changing dtypes, checks or failure order."""
import base64
import hashlib
import threading

import pytest

torch = pytest.importorskip("torch")  # the CPU suite has no torch; a KernelBox environment does

from kernelbox import _run_buffers as b, _seed_prefetch as prefetch
from kernelbox.staging_owner import owner_dir


@pytest.fixture
def pages(monkeypatch, tmp_path):
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: 1 << 30)
    monkeypatch.setenv("KBOX_ONE_OFF_FILE_ROOT", str(tmp_path))
    monkeypatch.setattr(b, "_SEED_DEVICE_CACHE_MIN_BYTES", 0)
    monkeypatch.setattr(prefetch, "_MIN_PAGE", 1)

    def put(i, owner="x"):
        raw = bytes([i]) * 255
        sha = hashlib.sha256(raw).hexdigest()
        name = f"staging/{owner_dir(owner)}/blob-{sha}.bin"
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
        return dict(file=name, sha256=sha)
    return put


def _apply(views, seeds, resolver=None):
    data = {"buffers": []}
    echoes = b._apply_output_seeds(torch, views, list(enumerate(seeds)),
                                   profile=data, seed_resolver=resolver)
    return echoes, data["buffers"]


@pytest.mark.parametrize("width", [1, 2])
def test_file_profile_counts_reads_before_padding_and_only_on_cache_miss(pages, width):
    specs = [pages(i+1) for i in range(width)]
    memo = b._BatchSeedMemo([{"outputs": [{"seed": s} for s in specs], "benchmark": {}}])
    views = [torch.zeros(64) for _ in specs]
    echoes, cold = _apply(views, specs, memo)
    assert sum("overlap_read_s" in part for part in cold) == width - 1
    for echo, part, spec in zip(echoes, cold, specs, strict=True):
        assert echo == {"source": "file", "bytes": 255, "sha256": spec["sha256"]}
        assert part["file_bytes"] == 255 and part["nbytes"] == 256
        elapsed = [part["file_" + k + "_s"] for k in ("open", "read", "hash")]
        assert min(elapsed) >= 0
        assert sum(elapsed) <= part.get("overlap_read_s", part["resolve_s"]) + .0002
    again, warm = _apply(views, specs, memo)
    assert again == echoes and all(part["path"] == "device_cache" for part in warm)
    assert not any(k.startswith("file_") for part in warm for k in part)


@pytest.mark.parametrize("width", [2, 4])
def test_cold_readers_and_no_reread_when_resetting(monkeypatch, pages, width):
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: (width - 1) << 30)
    specs = [pages(i) for i in range(4)]
    views = [torch.empty(64, dtype=torch.int32) for _ in specs]
    memo = b._BatchSeedMemo([{"outputs": [{"seed": s} for s in specs], "benchmark": {}}])
    meet = threading.Barrier(width, timeout=5)
    threads = set()
    real = b._seed_raw_bytes

    def load(spec, **kwargs):
        threads.add(threading.get_ident())
        meet.wait()
        return real(spec, **kwargs)

    monkeypatch.setattr(b, "_seed_raw_bytes", load)
    echoes, buffers = _apply(views, specs, memo)
    assert len(threads) == width
    assert ["overlap_read_s" in buf for buf in buffers] == [i % width != 0 for i in range(4)]
    assert [e["sha256"] for e in echoes] == [s["sha256"] for s in specs]
    assert memo.device.hits == 0
    for view in views:
        view.fill_(3)
    again, cached = _apply(views, specs, memo)
    assert memo.device.hits == 4 and again == echoes
    assert all(buf["path"] == "device_cache" and "overlap_read_s" not in buf for buf in cached)
    for i, view in enumerate(views):
        assert view.numpy().tobytes() == bytes([i]) * 255 + b"\0"
    memo.release()


@pytest.mark.parametrize("first_bad", [True, False])
def test_error_order_when_second_file_is_wrong(monkeypatch, tmp_path, pages, first_bad):
    specs = [pages(4), pages(5)]
    views = [torch.zeros(64, dtype=torch.int32) for _ in specs]
    for s in specs[0 if first_bad else 1:]:
        (tmp_path / s["file"]).write_bytes(b"wrong")
    done = threading.Event()
    real = b._seed_raw_bytes

    def load(spec, **kwargs):
        if spec == specs[0]:
            assert done.wait(timeout=5)
            return real(spec, **kwargs)
        try:
            return real(spec, **kwargs)
        finally:
            done.set()

    monkeypatch.setattr(b, "_seed_raw_bytes", load)
    with pytest.raises(ValueError, match=r"outputs\[%d\].*sha256" % (0 if first_bad else 1)):
        _apply(views, specs)
    assert not torch.any(views[1])
    assert bool(torch.any(views[0])) != first_bad


def test_never_pair_mutable_shared_or_duplicate_data(pages):
    a, b2 = pages(1), pages(2)
    shared = "staging/share-" + "a" * 32 + "/blob-" + a["sha256"] + ".bin"
    views = [torch.zeros(64) for _ in range(2)]
    for spec in (a, dict(file=b2["file"]), dict(a, file=shared), pages(3, owner="other"),
                 dict(b2, nonfinite={"nan": [1]}), dict(b2, sha256=a["sha256"]), {}):
        assert not list(prefetch._groups(views, [(0, a), (1, spec)], None))
    with prefetch.file_reads(views, [(0, a), (1, b2)], real_identity, fixed=True) as read:
        assert read is None


def test_cold_control_table_can_finish_while_the_worker_starts(monkeypatch, tmp_path):
    """A control-only swap used to spend another half-second after layout."""
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: 2 << 30)
    monkeypatch.setenv("KBOX_ONE_OFF_FILE_ROOT", str(tmp_path))
    raw = bytes(range(256)) * 5472
    sha = hashlib.sha256(raw).hexdigest()
    name = f"staging/{owner_dir('table')}/blob-{sha}.bin"
    path = tmp_path / name
    path.parent.mkdir(parents=True)
    path.write_bytes(raw)
    spec = {"file": name, "sha256": sha}
    layout = [(torch.uint8, len(raw))]
    done = threading.Event()
    real = b._seed_raw_bytes

    def load(*args, **kwargs):
        answer = real(*args, **kwargs)
        done.set()
        return answer

    monkeypatch.setattr(b, "_seed_raw_bytes", load)
    with prefetch.file_reads(layout, [(0, spec)], None, fixed=True, layout=True) as read:
        assert read is not None and done.wait(5)
        stats = {}
        result, echo = read(0, spec, len(raw), stats)
        assert result == raw and echo["sha256"] == sha
        assert "overlap_read_s" in stats


def real_identity(spec, **kwargs):
    return spec


@pytest.mark.parametrize("mib,widths", [
    (0, []), (1023, []), (1024, [1, 1, 1]), (2048, [2, 2]),
    (3072, [3, 2]), (32768, [3, 2])])
def test_limit_counts_background_buffers_only(monkeypatch, pages, mib, widths):
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: mib << 20)
    views = [torch.empty(64) for _ in range(7)]
    jobs = prefetch._groups(views, list(enumerate(pages(i) for i in range(7))), None)
    assert [len(group) for _, group in jobs] == widths


def test_a_late_page_cannot_override_an_earlier_refusal(monkeypatch, pages, tmp_path):
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: 10 << 30)
    specs = [pages(i) for i in range(1, 5)]
    views = [torch.zeros(64, dtype=torch.int32) for _ in specs]
    for s in specs[1:]:
        (tmp_path / s["file"]).write_bytes(b"wrong")
    with pytest.raises(ValueError, match=r"outputs\[1\].*sha256"):
        _apply(views, specs)
    assert torch.any(views[0])
    assert not any(torch.any(t) for t in views[1:])


@pytest.mark.parametrize("foreground", [True, False])
def test_an_unavailable_second_allocation_falls_back(monkeypatch, pages, foreground):
    main = threading.get_ident()
    real = b._seed_raw_bytes
    calls = []

    def load(spec, **kwargs):
        calls.append(spec)
        if (main == threading.get_ident()) == foreground and calls.count(spec) == 1 and (
                not foreground or spec == specs[0]):
            raise MemoryError()
        return real(spec, **kwargs)

    monkeypatch.setattr(b, "_seed_raw_bytes", load)
    specs = [pages(7), pages(8)]
    echoes, buffers = _apply([torch.empty(64) for _ in specs], specs)
    assert [e["sha256"] for e in echoes] == [s["sha256"] for s in specs]
    assert calls.count(specs[1]) == 2
    assert calls.count(specs[0]) == 1 + int(foreground)
    assert not any("overlap_read_s" in x for x in buffers)


def test_layout_reads_start_before_binding_and_reuse_only_matching_recipes(pages, monkeypatch):
    specs = [pages(1), pages(2)]
    memo = b._BatchSeedMemo([{"outputs": [{"seed": s} for s in specs], "benchmark": {}}])
    finished = threading.Event()
    calls = []
    real = b._seed_raw_bytes

    def load(spec, **kwargs):
        calls.append(spec)
        result = real(spec, **kwargs)
        finished.set()
        return result

    monkeypatch.setattr(b, "_seed_raw_bytes", load)
    layout = [(torch.int32, 64)] * len(specs)
    initial = list(enumerate(specs))
    with prefetch.file_reads(layout, initial, memo, fixed=True, layout=True) as read:
        assert finished.wait(5) and calls == [specs[1]]
        views = [torch.empty(64, dtype=torch.int32) for _ in specs]
        profile = {"buffers": []}
        echo = b._apply_output_seeds(torch, views, initial, profile=profile,
                                     seed_resolver=memo, layout_read=read)
    assert calls == specs[::-1]
    assert [e["sha256"] for e in echo] == [s["sha256"] for s in specs]
    assert "overlap_read_s" in profile["buffers"][1]
    with prefetch.file_reads(layout, initial, memo, fixed=True, layout=True) as read:
        assert read is None
    memo.release()

    with prefetch.file_reads(layout, initial, None, fixed=True, layout=True) as read:
        other = pages(3)
        data, reply = read(1, other, 256, {})
        assert data == bytes([3]) * 255 + b"\0" and reply["sha256"] == other["sha256"]


def test_one_immutable_page_can_overlap_the_layout_but_a_layout_refusal_wins(pages, tmp_path):
    spec = pages(7)
    layout = [(torch.int32, 64)]
    with prefetch.file_reads(layout, [(0, spec)], None, fixed=True, layout=True) as read:
        part = {}
        data, _ = read(0, spec, 256, part)
        assert "overlap_read_s" in part and data == bytes([7]) * 255 + b"\0"
    (tmp_path / spec["file"]).write_bytes(b"wrong")
    with pytest.raises(RuntimeError, match="failed to allocate"):
        with prefetch.file_reads(layout, [(0, spec)], None, fixed=True, layout=True):
            raise RuntimeError("failed to allocate")


def test_layout_overlaps_all_six_files_with_four_readers(monkeypatch, pages):
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: 5 << 30)
    seeds = [(i, pages(i)) for i in range(6)]
    original = b._seed_raw_bytes
    lock, finished = threading.Lock(), threading.Event()
    together = threading.Barrier(4, timeout=5)
    threads, done = set(), set()

    def load(spec, **opts):
        if spec in [pair[1] for pair in seeds[:4]]:
            together.wait()
        result = original(spec, **opts)
        with lock:
            threads.add(threading.get_ident())
            done.add(spec["sha256"])
            if len(done) == len(seeds):
                finished.set()
        return result

    monkeypatch.setattr(b, "_seed_raw_bytes", load)
    layout = [(torch.int32, 64)] * 6
    with prefetch.file_reads(layout, seeds, None, fixed=True, layout=True) as read:
        assert finished.wait(5) and len(threads) == 4
        for i, spec in seeds:
            part = {}
            raw, echo = read(i, spec, 256, part)
            assert raw == bytes([i]) * 255 + b"\0" and echo["sha256"] == spec["sha256"]
            assert "overlap_read_s" in part


@pytest.mark.parametrize("gib,expected", [(3, [3, 1]), (4, [3, 1]), (5, [6]), (20, [6])])
def test_layout_bound_and_owner_are_checked_before_priming(monkeypatch, pages, gib, expected):
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: gib << 30)
    seeds = [(i, pages(i)) for i in range(6)]
    def widths(mib):
        layout = [(torch.uint8, mib << 20)] * 6
        return [len(group) for _, group in prefetch._groups(layout, seeds, None, layout=True)]
    assert widths(190) == expected
    assert widths(256) == [3, 1]
    seeds[-1] = 5, pages(5, owner="other")
    assert widths(64) == [3]


def _batch(first, control, expected):
    return [{"outputs": [{"spec": "float32;n=64", "seed": first,
                          "expected": dict(expected, atol=1e-4, compare_elem="f32")}]},
            {"outputs": [{"spec": "float32;n=64", "seed": first, "expected": expected},
                         {"spec": "float32;n=64", "seed": control}]}]


def _binary(root, data, owner="x"):
    digest = hashlib.sha256(data).hexdigest()
    name = f"staging/{owner_dir(owner)}/blob-{digest}.bin"
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return {"cubins_b64": [{"file": name, "sha256": digest}]}


def test_later_cubin_can_read_during_first_item_once(pages, tmp_path, monkeypatch):
    from kernelbox import _run_gpu
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: 2 << 30)
    raw = b"\x7fELF" + bytes(1024)
    one, two, three = [_binary(tmp_path, b) for b in (raw+b"a", raw, raw)]
    items = [one, two, three]
    memo = b._BatchSeedMemo(items)
    real = _run_gpu.resolve_cubin_refs
    done = threading.Event()
    calls = []

    def read(entry):
        calls.append(entry["cubins_b64"][0]["file"])
        real(entry)
        done.set()

    monkeypatch.setattr(_run_gpu, "resolve_cubin_refs", read)
    with prefetch.batch_files(items, memo):
        assert done.wait(5)
        assert calls == [two["cubins_b64"][0]["file"]]
        assert prefetch.take_cubin(one, memo) == 0
        assert prefetch.take_cubin(_binary(tmp_path, raw, "y"), memo) == 0
        assert prefetch.take_cubin(two, memo) > 0
        assert two["cubins_b64"] == [base64.b64encode(raw).decode()]
        assert prefetch.take_cubin(three, memo) == 0
        assert isinstance(three["cubins_b64"][0], dict)
    assert memo.ahead is None


def test_cubin_preload_keeps_normal_digest_and_elf_errors(pages, tmp_path, monkeypatch):
    from kernelbox import _run_gpu
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: 2 << 30)
    bad = _binary(tmp_path, b"not an elf")
    changed = _binary(tmp_path, b"\x7fELFtest")
    (tmp_path / changed["cubins_b64"][0]["file"]).write_bytes(b"\x7fELFother")
    items = [{}, bad, changed]
    memo = b._BatchSeedMemo(items)
    with prefetch.batch_files(items, memo):
        assert len(memo.ahead) == 2
        for item, message in ((bad, "ELF magic"), (changed, "stale or overwritten staging")):
            assert prefetch.take_cubin(item, memo) == 0
            with pytest.raises(ValueError, match=message):
                _run_gpu.resolve_cubin_refs(item)
        assert not memo.ahead


def test_cubin_preload_preserves_headroom_and_skips_arbitrary_paths(pages):
    items = [{"cubins_b64": [pages(i)]} for i in range(32)]
    assert not prefetch._later_cubins(items, 32 << 20)
    assert 0 < len(prefetch._later_cubins(items, 128 << 20)) < len(items)-1
    for spec in ({"file": "staging/user-data.bin", "sha256": "0"*64},
                 dict(pages(0), data_z64="bad"), dict(pages(1), sha256="1"*64)):
        assert not prefetch._later_cubins([{}, {"cubins_b64": [spec]}], 128 << 20)
    assert not prefetch._later_cubins([{}, {"cubins_b64": [pages(1), pages(2)]}], 128 << 20)


def test_answer_and_later_control_overlap_first_worker_and_run_once(pages, monkeypatch):
    from kernelbox import one_off_run as oor, _run_returns as returns, _worker_pool
    from rsi_core import speculate
    monkeypatch.setattr(speculate, "mem_available", lambda: 2 << 30)
    first, control, expected = (pages(i) for i in (1, 2, 3))
    items = _batch(first, control, expected)
    started = {s["file"]: threading.Event() for s in (expected, control)}
    reads = []
    load = b._seed_raw_bytes

    def record(spec, **kwargs):
        path = spec["file"]
        reads.append(path)
        started[path].set()
        return load(spec, **kwargs)

    monkeypatch.setattr(b, "_seed_raw_bytes", record)
    monkeypatch.setattr(_worker_pool, "isolated_width", lambda n: 1)

    def run(i, item, resolver, refs):
        if not i:
            assert all(event.wait(5) for event in started.values())
        data = returns._expected_bytes(item["outputs"][0]["expected"], nbytes=256,
                                       label="outputs[0].expected", resolver=resolver)
        assert data == bytes([3]) * 255 + b"\0"
        if i:
            with prefetch.file_reads([(torch.float32, 64)], [(0, control)], resolver,
                                     fixed=True, layout=True) as read:
                assert read is None
            view = torch.zeros(64)
            _, stats = _apply([view], [control], resolver)
            assert bytes(view.view(torch.uint8)) == bytes([2]) * 255 + b"\0"
            assert stats[0]["file_bytes"] == 255 and "overlap_read_s" in stats[0]
        return {"ok": True}

    with oor._BatchContext.open(items, items) as batch:
        assert batch.run_isolated(items, run) == [{"ok": True}] * 2
        assert batch.seed_resolver.ahead is None
    assert sorted(reads) == sorted(started)


def test_batch_wrong_size_and_digest_still_fail_at_requested_field(pages, tmp_path):
    first, control, expected = (pages(i) for i in (1, 2, 3))
    (tmp_path / expected["file"]).write_bytes(b"wrong")
    items = _batch(first, control, expected)
    memo = b._BatchSeedMemo(items)
    with prefetch.batch_files(items, memo):
        assert len(memo.ahead) == 2
        with pytest.raises(ValueError, match=r"outputs\[1\].seed: staged file is 255"):
            memo(control, nbytes=4, label="outputs[1].seed")
        with pytest.raises(ValueError, match=r"outputs\[0\].expected: staged file .*sha256"):
            memo.expected_file(expected, nbytes=256, label="outputs[0].expected")
        assert not memo.expected
        assert memo(control, nbytes=256, label="seed")[0] == bytes([2]) * 255 + b"\0"
    assert memo.ahead is None


def test_batch_files_bounded_by_owner_headroom_and_resolver(pages, monkeypatch):
    from rsi_core import speculate
    first, control, expected = (pages(i) for i in (1, 2, 3))
    items = _batch(first, control, expected)
    memo = b._BatchSeedMemo(items)
    assert len(prefetch._later_files(items, memo, 256)) == 1
    assert not prefetch._later_files(items, memo, 255)
    assert not prefetch._later_files(_batch(first, pages(4, owner="y"), expected), memo, 4096)
    items[1]["outputs"][1]["spec"] = "float32;n=9999999"
    assert len(prefetch._later_files(items, memo, 128 << 20)) == 1
    monkeypatch.setattr(speculate, "mem_available", lambda: (1 << 30) - 1)
    with prefetch.batch_files(items, memo):
        assert memo.ahead is None


def test_batch_no_reader_available_and_earlier_failure_wins(monkeypatch, pages, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    first, control, expected = (pages(i) for i in (1, 2, 3))
    items = _batch(first, control, expected)
    memo = b._BatchSeedMemo(items)
    (tmp_path / control["file"]).unlink()
    with pytest.raises(ValueError, match="bad layout"), prefetch.batch_files(items, memo):
        assert memo.ahead
        raise ValueError("bad layout")
    assert memo.ahead is None

    def unavailable(*args, **kwargs):
        raise RuntimeError("no thread")

    monkeypatch.setattr(ThreadPoolExecutor, "submit", unavailable)
    with prefetch.batch_files(items, memo):
        assert memo.ahead is None
        assert memo.expected_file(expected, nbytes=256, label="answer") == bytes([3]) * 255 + b"\0"

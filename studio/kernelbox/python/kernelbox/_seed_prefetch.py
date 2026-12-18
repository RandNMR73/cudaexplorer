"""Overlap verified weight files within a fixed fraction of spare host memory."""
from __future__ import annotations

from contextlib import contextmanager
import time


# Opening a staged control table can cost as much as binding the whole
# device layout. Include the same sizes that qualify for device reuse.
_MIN_PAGE = 1 << 20
_MAX_READERS = 4
_MAX_LAYOUT_BYTES = 1280 << 20
_MAX_AHEAD_BYTES = 128 << 20


def _later_files(items, resolver, limit):
    """Small cold controls and answers independent of the CUDA layout.

    The first layout already overlaps its weight reads with allocation. Give
    it priority. A later item can change the padded length of the same file.
    """
    from ._run_buffers import _DeviceSeedCache
    from ._run_returns import _EXPECTED_JUDGING_KEYS, _spec_static_size
    jobs = {}
    first = set()
    owner = None
    for j, item in enumerate(items):
        if not isinstance(item, dict) or not isinstance(item.get("outputs"), list):
            continue
        for i, output in enumerate(item["outputs"]):
            if not isinstance(output, dict):
                continue
            for kind in ("seed", "expected"):
                spec = output.get(kind)
                if not isinstance(spec, dict) or "file" not in spec:
                    continue
                if kind == "expected":
                    spec = {k: v for k, v in spec.items() if k not in _EXPECTED_JUDGING_KEYS}
                if set(spec) != {"file", "sha256"}:
                    continue
                recipe = _DeviceSeedCache.recipe(spec)
                if recipe is None:
                    continue
                folder = spec["file"].rsplit("/", 1)[0]
                if owner is None:
                    owner = folder
                if owner != folder:
                    return {}
                if kind == "seed" and j == 0:
                    first.add(recipe)
                    continue
                if kind == "seed" and (recipe in first or resolver.device.has_recipe(recipe)):
                    continue
                _, n = _spec_static_size(output.get("spec"))
                if (n is None or not _MIN_PAGE <= n <= min(limit, 32 << 20)
                        or (recipe, n) in jobs or len(jobs) >= 32):
                    continue
                jobs[recipe, n] = i, dict(spec), n
                limit -= n
    return jobs


def _owned_cubin(item):
    # Do not change the error order of a multi-module item. Like seeds,
    # an owned staged binary has an immutable name containing its digest.
    from ._run_buffers import _DeviceSeedCache
    refs = item.get("cubins_b64") if isinstance(item, dict) else None
    if isinstance(refs, list) and len(refs) == 1 and isinstance(refs[0], dict):
        spec = refs[0]
        if set(spec) == {"file", "sha256"}:
            return _DeviceSeedCache.recipe(spec)
    return None


def _later_cubins(items, limit):
    """Charge each read at the maximum binary size before touching the store."""
    from ._run_gpu import _MAX_CUBIN_REF_BYTES
    # Up to two readers hold input bytes and an encoded copy in flight.
    # The completed results retain just the base64 text.
    encoded = 4 * ((_MAX_CUBIN_REF_BYTES + 2) // 3)
    limit -= 2 * (_MAX_CUBIN_REF_BYTES + encoded)
    jobs = {}
    first = _owned_cubin(items[0])
    for item in items[1:]:
        if limit < encoded:
            break
        key = _owned_cubin(item)
        if key is not None and key != first and key not in jobs:
            jobs[key] = dict(item["cubins_b64"][0])
            limit -= encoded
    return jobs


def _read_cubin(spec):
    from ._run_gpu import resolve_cubin_refs
    start = time.monotonic()
    item = {"cubins_b64": [spec]}
    resolve_cubin_refs(item)
    return item["cubins_b64"][0], time.monotonic() - start


def take_cubin(payload, resolver):
    """Consume one verified read at its ordinary use site. Retry failures in order."""
    from ._run_buffers import _BatchSeedMemo
    if type(resolver) is not _BatchSeedMemo or not resolver.ahead:
        return 0.0
    key = _owned_cubin(payload)
    if key is None:
        return 0.0
    job = resolver.ahead.pop(("cubin", key), None)
    if job is None:
        return 0.0
    try:
        text, duration = job.result()
    except (OSError, ValueError, TypeError, RuntimeError, MemoryError):
        return 0.0
    payload["cubins_b64"][0] = text
    return round(duration, 6)


@contextmanager
def batch_files(items, resolver):
    """Read once on the host while the first isolated worker starts.

    Futures live only for this call and carry no tensors. Submit at most
    two readers, leaving the large weight files their own layout pool.
    """
    from ._run_buffers import _BatchSeedMemo, _seed_raw_bytes
    if len(items) < 2 or type(resolver) is not _BatchSeedMemo or resolver.ahead is not None:
        yield
        return
    from ._seed_device import generator_fixed
    from rsi_core import speculate
    spare = speculate.mem_available()
    limit = min(_MAX_AHEAD_BYTES, spare // 16, resolver.limit - resolver.bytes)
    jobs = {}
    if spare >= 1 << 30 and limit >= _MIN_PAGE and generator_fixed():
        jobs = _later_files(items, resolver, limit)
    cubins = _later_cubins(items, limit - sum(n for _, _, n in jobs.values())) if spare >= 1 << 30 else {}
    if not jobs and not cubins:
        yield
        return
    from concurrent.futures import ThreadPoolExecutor
    pool = None
    try:
        try:
            pool = ThreadPoolExecutor(max_workers=min(2, len(jobs) + len(cubins), spare >> 30),
                                      thread_name_prefix="batch-read")
            ahead = {k: pool.submit(_read_one, _seed_raw_bytes, *page)
                     for k, page in jobs.items()}
            ahead.update({("cubin", k): pool.submit(_read_cubin, spec) for k, spec in cubins.items()})
            resolver.ahead = ahead
        except (RuntimeError, MemoryError):
            if pool is not None:
                pool.shutdown(wait=True, cancel_futures=True)
                pool = None
        yield
    finally:
        resolver.ahead = None
        if pool is not None:
            pool.shutdown(wait=True, cancel_futures=True)


def _pages(views, seeds, device, *, layout=False):
    from ._run_buffers import _DeviceSeedCache, _MAX_DECODED_BLOB_BYTES
    seen = set()
    for i, spec in seeds:
        # Keep arbitrary paths, missing digests, sparse edits and shared blobs
        # on the ordinary synchronous path. No filesystem lookup at planning time.
        if (not isinstance(spec, dict) or set(spec) != {"file", "sha256"}
                or _DeviceSeedCache.recipe(spec) is None or spec["file"] in seen
                or type(i) is not int or not 0 <= i < len(views)):
            continue
        seen.add(spec["file"])
        view = views[i]
        if layout:
            # bind has resolved the output sizes and checked the total.
            # No addresses or CUDA objects cross into the helper thread.
            dtype, count = view
            itemsize = getattr(dtype, "itemsize", None)
            if (type(count) is not int or type(itemsize) is not int
                    or device is not None and device.has_recipe(device.recipe(spec))):
                continue
            n = count * itemsize
        else:
            n = view.numel() * view.element_size()
        if not _MIN_PAGE <= n <= _MAX_DECODED_BLOB_BYTES:
            continue
        if not layout and device is not None and device.contains(device.key(spec, view)):
            continue
        yield i, dict(spec), n


def _groups(views, seeds, device, *, layout=False):
    from rsi_core import speculate
    pages = list(_pages(views, seeds, device, layout=layout))
    if not pages:
        return
    spare = speculate.mem_available()
    # Launch all reads before binding if the complete cold set fits.
    # Otherwise overlap only the peers of the foreground read. Limit
    # retained pages to one quarter of host and container headroom.
    readers = min(_MAX_READERS, spare >> 30)
    if not readers:
        return
    if (layout and readers >= min(_MAX_READERS, len(pages))
            and sum(n for _, _, n in pages) <= min(spare // 4, _MAX_LAYOUT_BYTES)
            and len({spec["file"].rsplit("/", 1)[0] for _, spec, _ in pages}) == 1):
        yield pages[0][0], pages
        return
    limit = min(_MAX_READERS - 1, readers)
    group = []
    owner = None
    for page in pages:
        folder = page[1]["file"].rsplit("/", 1)[0]
        if owner != folder or len(group) > limit:
            if len(group) > 1:
                yield group[0][0], group[1:]
            group = []
            owner = folder
        group.append(page)
    if len(group) > 1:
        yield group[0][0], group[1:]


def _read_one(read, i, spec, n):
    profile = {}
    start = time.monotonic()
    result = read(spec, nbytes=n, label=f"outputs[{i}].seed", file_profile=profile)
    profile["overlap_read_s"] = round(time.monotonic() - start, 6)
    return result, profile


@contextmanager
def file_reads(views, seeds, resolver, *, fixed, layout=False):
    """Use up to four concurrent readers. Surface every failure in output order.

    The helper thread has no tensors and calls the same path and digest checks
    as the sequential reader. Joining the pool also covers an early exception.
    """
    from ._run_buffers import _BatchSeedMemo, _seed_raw_bytes
    groups = {}
    if (layout or len(seeds) > 1) and fixed and (resolver is None or type(resolver) is _BatchSeedMemo):
        if resolver is not None and resolver.ahead:
            booked = {recipe for recipe, _ in resolver.ahead}
            seeds = [(i, spec) for i, spec in seeds
                     if resolver.device.recipe(spec) not in booked]
        groups = dict(_groups(views, seeds, getattr(resolver, "device", None), layout=layout))
    if not groups:
        yield None
        return

    from concurrent.futures import ThreadPoolExecutor
    workers = min(_MAX_READERS, max(map(len, groups.values())))
    with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="staged-read") as pool:
        pending = {}

        def fall_back():
            pool.shutdown(wait=True, cancel_futures=True)
            pending.clear()
            groups.clear()

        def start(i):
            try:
                for peer in groups.pop(i):
                    pending[peer[0]] = peer, pool.submit(_read_one, _seed_raw_bytes, *peer)
            except (RuntimeError, MemoryError):
                # No reader thread was available. Keep ordinary resolution.
                fall_back()

        def resolve(i, spec, n, part):
            if i in pending:
                (_, original, size), job = pending.pop(i)
                if spec == original and n == size:
                    try:
                        (raw, echo), profile = job.result()
                    except MemoryError:
                        fall_back()
                    else:
                        part.update(profile)
                        return raw, echo
            if i in groups and not pending:
                start(i)
            load = resolver or _seed_raw_bytes
            try:
                return load(spec, nbytes=n, label=f"outputs[{i}].seed", file_profile=part)
            except MemoryError:
                if not pending:
                    raise
                # The extra allocation may have crowded out the ordinary
                # foreground read. Release it before retrying in order.
                fall_back()
            return load(spec, nbytes=n, label=f"outputs[{i}].seed", file_profile=part)

        try:
            if layout:
                start(next(iter(groups)))
            yield resolve
        finally:
            pending.clear()

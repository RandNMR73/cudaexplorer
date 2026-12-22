"""What a release does by itself, unlike the rest of this folder: it packs small files into one archive, which the next
start opens whole. NVRTC's previews never get into a saved copy, though every other file beside a source does."""
import zipfile
from pathlib import Path

import persist
from lineinfo_split import items
# The same tests with the archive on: a save goes over newer edits, and its last round holds the writers.
from test_persist_native import (  # noqa: F401
    state,
    test_a_call_log_that_is_renamed_during_a_save_is_a_newer_edit,
    test_a_state_whose_store_is_gone_never_empties_the_saved_copy,
    test_an_old_lease_answer_in_the_last_round_is_no_lost_lease,
    test_no_further_round_when_the_caller_says_so,
    test_the_last_round_holds_the_writers_so_steady_work_cannot_starve_a_save,
    test_the_last_round_makes_no_edit_wait_for_a_large_copy,
)
from test_save_hardening import SAVED, dep, write  # noqa: F401

import pytest


@pytest.fixture(autouse=True)
def every_file_by_its_name():
    """The release's own setting."""
    assert persist.COMPACT_DEFAULT is True


def test_a_studio_saves_into_the_archive_and_the_next_start_opens_it(dep, tmp_path):  # noqa: F811
    app, d = dep
    write(app, "work/k/k.cu", b"first")
    write(app, "work/k/notes.txt", b"beside the source")
    d.mark_dirty()
    assert d.sync()["changed"]
    write(app, "work/k/k.cu", b"the newest edit")
    d.mark_dirty()
    assert d.save_now()["state"] == "saved"
    saved = Path(app.VOL, SAVED)
    manifest = persist._read_manifest(str(saved))
    assert manifest["schema"] == persist.PACK_SCHEMA and (saved / persist.PACK_PATH).is_file()
    assert not (saved / "work/k/k.cu").exists(), "it lies in the archive alone"
    opened = tmp_path / "opened"
    persist.restore(str(saved), str(opened))
    assert (opened / "work/k/k.cu").read_bytes() == b"the newest edit"
    assert (opened / "work/k/notes.txt").read_bytes() == b"beside the source"


@pytest.mark.parametrize("final", [False, True], ids=["while-it-runs", "at-the-exit"])
def test_an_edit_during_a_save_gets_into_the_archive(dep, monkeypatch, final):  # noqa: F811
    app, d = dep
    path = Path(write(app, "data/in_progress.json", b"first edit"))
    write_records, rounds = persist._write_records, []

    def edited(*args):
        write_records(*args)
        rounds.append(1)
        if len(rounds) == 1:
            path.write_bytes(b"the second edit")
    monkeypatch.setattr(persist, "_write_records", edited)
    d.mark_dirty()
    report = d.sync(final=final)
    assert report["changed"] and report["source_retries"] == 1 and not report["failed"]
    with zipfile.ZipFile(Path(app.VOL, SAVED, persist.PACK_PATH)) as archive:
        assert archive.read("data/in_progress.json") == b"the second edit"


@pytest.mark.parametrize("mode", ["essentials", "full"])
@pytest.mark.parametrize("compact", [None, False], ids=["archive", "single-files"])
def test_a_preview_cubin_is_never_saved(tmp_path, mode, compact):
    local, volume, opened = tmp_path / "local", tmp_path / "volume", tmp_path / "opened"
    items.prepare(str(local / "data"))
    items.ensure_work_layout(str(local / "work"))
    kept = ["work/k/k.cu", "work/k/notes.txt", "work/k/split.cubin"]
    previews = ["work/k/split.preview.0a1b2c.cubin", "work/k/launches/split.preview.ff00.cubin"]
    for name in kept + previews:
        path = local / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(name.encode())
    assert persist.mirror(str(local), str(volume), mode, 1 << 30, compact=compact)["changed"]
    names = persist._read_manifest(str(volume))["files"]
    assert set(kept) <= set(names) and not set(previews) & set(names)
    persist.restore(str(volume), str(opened))
    assert [(opened / name).is_file() for name in kept + previews] == [True] * 3 + [False] * 2


def test_a_start_walks_the_settings_dict_once(dep, monkeypatch):  # noqa: F811
    app, d = dep

    def again():
        pytest.fail("the start read the settings a second time")
    monkeypatch.setattr(app, "load_settings_rev", again)
    d.read_settings()
    assert d.settings_rev == 1


def test_the_status_says_where_the_studio_runs_and_whether_it_is_stopping(dep, monkeypatch):  # noqa: F811
    app, d = dep
    monkeypatch.setenv("MODAL_REGION", "eu-west")
    container = d.status()["container"]
    assert container["region"] == "eu-west" and container["requests_enter"] == app.ROUTING_REGION
    assert "placement_note" in container and container["retiring"] is False

"""Legality replies say when and how silicon was run (date, method, driver), as each shipped silicon_legality.json
records it in _meta, and the shipped files name no experiment or path of the measurements behind them."""
import json
import re
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

ISA = Path(__file__).resolve().parents[2] / "sass-isa"
SCHEMAS = ISA / "schemas"
SHIPPED = ("sm_89", "sm_90a", "sm_100a", "sm_103a", "sm_120a")
RUN = {"date", "method", "driver"}


@pytest.fixture
def EV(monkeypatch):
    for p in (ISA, ISA / "tools"):
        monkeypatch.syspath_prepend(str(p))
    from viewer.server import evidence
    return evidence


def _app(arch):
    return SimpleNamespace(
        cfg=SimpleNamespace(silicon_legality=None), arch=arch, schemas_dir=str(SCHEMAS),
        arch_paths={arch: str(SCHEMAS / arch / "schema.json")},
        evidence=SimpleNamespace(legality=SimpleNamespace(lock=threading.RLock(), store={}, version=0)))


@pytest.mark.parametrize("arch", SHIPPED)
def test_the_reply_says_when_and_how_the_arch_was_measured(EV, arch):
    shipped = json.loads((SCHEMAS / arch / "silicon_legality.json").read_text())["_meta"]
    legality = EV._legality(_app(arch), arch)
    assert legality, "the shipped file is not bound to the shipped schema"
    meta = EV._legality_meta(legality)
    assert {key: meta[key] for key in RUN} == {key: shipped[key] for key in RUN}
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", meta["date"]) and meta["method"] and meta["driver"]


@pytest.mark.parametrize("arch", SHIPPED)
def test_a_shipped_file_keeps_only_what_a_reader_can_use(arch):
    text = (SCHEMAS / arch / "silicon_legality.json").read_text()
    data = json.loads(text)
    assert set(data) == {"_meta", "verdicts"}
    assert set(data["_meta"]) == {"arch", "schema_sha", "silicon", "gpu"} | RUN
    for verdict in data["verdicts"].values():
        for row in [verdict, *verdict.get("settings", [])]:
            assert not {"evidence", "note"} & set(row), row.get("text")
    assert not re.search(r"experiment|producer|\bE\d{4}\b|measured/|/Users|/home", text)

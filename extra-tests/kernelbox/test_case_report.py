"""The standalone accuracy report pairs outputs by number, compares exactly and ships its notices."""
import html
import json
from pathlib import Path

import numpy as np
import pytest

from kernelbox import report

h5py = pytest.importorskip("h5py")


def write_case(path, **datasets):
    with h5py.File(path, "w") as f:
        for key, value in datasets.items():
            f[key] = value
    return str(path)


def outputs(path):
    """The file's entry in the report, and its outputs by their number."""
    entry = report.build_report([path], atol=0, rtol=0)["files"][0]
    return entry, {o["index"]: o for o in entry["outputs"]}


# ---- which outputs are compared ----

def test_outputs_pair_by_number_not_position(tmp_path):
    path = write_case(tmp_path / "sparse.h5", expected_0=np.array([1.0]),
                      expected_1=np.array([2.0]), got_1=np.array([1.0]))
    entry, by_number = outputs(path)
    assert entry["has_got"]
    assert "has no got_0" in by_number[0]["error"] and "metrics" not in by_number[0]
    assert "error" not in by_number[1]
    assert by_number[1]["metrics"]["mismatch"] == 1
    assert by_number[1]["metrics"]["exact_pct"] == 0


def test_a_file_of_references_only_is_not_a_fault(tmp_path):
    path = write_case(tmp_path / "ref.h5", expected_0=np.ones(3), expected_2=np.zeros(2))
    entry, by_number = outputs(path)
    assert sorted(by_number) == [0, 2] and not entry["has_got"]
    assert not any("error" in o or "metrics" in o for o in by_number.values())


def test_extra_duplicate_and_misshaped_outputs_are_reported(tmp_path):
    path = write_case(tmp_path / "bad.h5",
                      expected=np.ones(2), expected_0=np.ones(2), got_0=np.ones(2),
                      expected_1=np.ones(4), got_1=np.ones((2, 2)),
                      got_3=np.ones(1))
    _entry, by_number = outputs(path)
    assert "stored more than once (expected, expected_0)" in by_number[0]["error"]
    assert "got_1 shape [2, 2] != expected_1 shape [4]" in by_number[1]["error"]
    assert "got_3 has no expected_3" in by_number[3]["error"]
    assert not any("metrics" in o for o in by_number.values())


def test_unreadable_outputs_are_reported_not_dropped(tmp_path):
    path = tmp_path / "odd.h5"
    with h5py.File(path, "w") as f:
        f["expected_0"] = f["got_0"] = np.ones(1)
        f["got_00"] = np.array([2 + 3j])
        f["got_2"] = np.array([4j])
        f["expected_3"] = np.ones(1)
        f["got_3"] = h5py.SoftLink("/expected_3")
        f["expected_4"] = h5py.Empty("f")
        f["got_4"] = np.ones(1)
    _entry, by_number = outputs(str(path))
    assert "stored more than once" in by_number[0]["error"] and "got_00" in by_number[0]["error"]
    assert "complex" in by_number[2]["error"]
    assert "is a link" in by_number[3]["error"]
    assert "expected_4" in by_number[4]["error"]
    assert not any("metrics" in o for o in by_number.values())


def test_an_empty_output_is_not_a_comparison(tmp_path):
    path = write_case(tmp_path / "empty.h5", expected_0=np.empty(0, np.float16),
                      got_0=np.empty(0, bool))
    o = outputs(path)[1][0]
    assert o["empty"] is True and "metrics" not in o and "error" not in o


def test_outputs_without_a_number(tmp_path):
    path = write_case(tmp_path / "label.h5", x=np.ones(2), expected_out=np.ones(2),
                      got_out=np.array([1.0, 2.0]))
    assert outputs(path)[1][0]["metrics"]["mismatch"] == 1             # the only output is output 0
    assert [key for key, _array in report.load_case(path)["inputs"]] == ["x"]
    path = write_case(tmp_path / "two.h5", expected_a=np.ones(1), expected_b=np.ones(1),
                      got_0=np.ones(1))
    by_number = outputs(path)[1]
    for key in ("expected_a", "expected_b"):
        assert f"{key} has no output number" in by_number[key]["error"]
    assert "got_0 has no expected_0" in by_number[0]["error"]


# ---- the metrics ----

def test_mixed_integer_and_float_compare_without_losing_bits():
    big = 2 ** 53
    m = report.case_metrics(np.array([float(big)]), np.array([big + 1], dtype=np.int64), 0, 0)
    assert (m["mismatch"], m["exact_pct"], m["max_abs"]) == (1, 0, 1.0)
    m = report.case_metrics(np.array([big + 1], dtype=np.int64), np.array([float(big)]), 0, 0)
    assert (m["mismatch"], m["max_abs"]) == (1, 1.0)
    m = report.case_metrics(np.array([float(big)]), np.array([big], dtype=np.int64), 0, 0)
    assert (m["mismatch"], m["exact_pct"]) == (0, 100)

    def equal(got, exp):
        return (report.signed_error(got, exp) == 0).all()

    top = np.array([2 ** 64 - 1], dtype=np.uint64)
    assert not equal(np.array([2.0 ** 64]), top)
    assert not equal(np.array([-1], dtype=np.int64), top)
    assert equal(np.array([7], dtype=np.int8), np.array([7], dtype=np.uint64))
    assert not equal(np.array([0.5]), np.array([0], dtype=np.int32))
    assert not equal(np.array([np.nan]), np.array([0], dtype=np.int32))
    assert not equal(np.float32([0.1]), np.float64([0.1]))


def test_integers_beside_floats_subtract_exactly():
    got = np.full(3, 2 ** 60 + 1, np.int64)
    exp = np.array([0.5, 2.0 ** 60 - 512, 2.0 ** 60])
    assert report.signed_error(got, exp).tolist() == [2.0 ** 60, 513.0, 1.0]
    got = np.full(3, 2 ** 63 + 5, np.uint64)
    assert (report.signed_error(got, np.full(3, 2.0 ** 63)) == 5.0).all()


def test_large_integer_differences_keep_their_exact_size():
    big = 2 ** 53
    m = report.case_metrics(np.array([float(big - 1)]), np.array([big + 1], np.int64), 1, 0)
    assert (m["max_abs"], m["mismatch"]) == (2.0, 1)
    m = report.case_metrics(np.array([float(big + 2)]), np.array([big + 1], np.int64), 1, 0)
    assert (m["max_abs"], m["mismatch"]) == (1.0, 0)
    m = report.case_metrics(np.array([2 ** 60 + 383], np.int64), np.array([2 ** 60 - 63], np.int64),
                            300, 0)
    assert (m["max_abs"], m["mismatch"]) == (446.0, 1)
    top, bottom = np.iinfo(np.int64).max, np.iinfo(np.int64).min
    m = report.case_metrics(np.array([top], np.int64), np.array([bottom], np.int64), 0, 0)
    assert m["max_abs"] == report._r(2 ** 64 - 1)          # metrics keep five digits


def test_relative_error_covers_nonzero_references_only():
    m = report.case_metrics(np.array([1.0, 2.0]), np.array([0.0, 1.0]), 0, 0)
    assert m["max_rel"] == 1.0 and m["zero_ref_diffs"] == 1
    m = report.case_metrics(np.array([1.0]), np.array([0.0]), 0, 0)
    assert m["max_rel"] is None and m["zero_ref_diffs"] == 1 and m["mismatch"] == 1
    m = report.case_metrics(np.array([np.nan, 1.0]), np.array([np.nan, np.nan]), 0, 0)
    assert m["special_bad"] == 1 and m["exact_pct"] == 50


def test_nonfinite_mismatches_are_infinite_errors():
    m = report.case_metrics(np.array([np.nan, np.inf]), np.array([0.0, 0.0]), 0, 0)
    assert m["zero_ref_diffs"] == 2 and m["special_bad"] == 2
    m = report.case_metrics(np.array([1.0, np.inf]), np.array([1.0, 3.0]), 0, 0)
    assert m["max_abs"] == "inf" and m["rmse"] == "inf" and m["ulp"]["max"] == "inf"
    assert m["max_rel"] == "inf"
    assert m["mismatch"] == 1
    # The metrics go into the page as JSON, which has no infinity.
    json.dumps(m, allow_nan=False)
    m = report.case_metrics(np.zeros(1), np.array([np.finfo(np.float64).max]), 0, 0)
    json.dumps(m, allow_nan=False)


def test_percentages_never_round_to_agreement():
    got = np.ones(20001)
    got[-1] = 1.0001
    m = report.case_metrics(got, np.ones(20001), 1e-3, 0)
    assert m["exact_pct"] < 100 and m["mismatch"] == 0


def test_ulp_distance_handles_byte_order_and_signed_zero():
    one = np.array([1.0], np.float32)
    up = np.nextafter(one, np.float32(2))
    assert report.ulp_diff(up.astype(">f4"), one.astype(">f4"))[0] == 1
    tiny = np.array([np.float16(2 ** -24)])
    assert report.ulp_diff(tiny, np.array([np.float16(-0.0)]))[0] == 1
    assert report.ulp_diff(np.float32([-0.0]), np.float32([0.0]))[0] == 0
    below = np.array([np.nextafter(np.float32(0), np.float32(-1))])
    zero = np.float32([0.0])
    assert report.ulp_diff(below, zero)[0] == report.ulp_diff(below, -zero)[0] == 1
    assert report.ulp_diff(below, -below)[0] == 2


# ---- the plots ----

def test_a_hidden_integer_difference_never_plots_as_zero(tmp_path):
    big = 2 ** 60
    # float(2**60 + 1) rounds to 2**60, so this pair really is equal; the int64 2**60 + 1 is not.
    path = write_case(tmp_path / "ints.h5", expected_0=np.array([big, 5], dtype=np.int64),
                      got_0=np.array([float(big + 1), 5.0]))
    assert outputs(path)[1][0]["metrics"]["mismatch"] == 0
    path = write_case(tmp_path / "ints2.h5", expected_0=np.array([big + 1, 5], dtype=np.int64),
                      got_0=np.array([float(big), 5.0]))
    o = outputs(path)[1][0]
    assert o["metrics"]["mismatch"] == 1 and o["metrics"]["max_abs"] == 1.0
    assert o["hist"]["zeros"] == 1                 # only the equal element
    assert max(v for row in o["heat"]["data"] for v in row if v is not None) == 1.0


def test_plots_and_tables_show_small_and_hidden_differences(tmp_path):
    path = write_case(tmp_path / "tiny.h5", x=np.array([0.0, 1.0]),
                      expected_0=np.array([1.0, 1.0]), got_0=np.array([1.0, 1.0 + 2 ** -52]))
    hist = outputs(path)[1][0]["hist"]
    assert sum(hist["counts"]) == 1 and hist["zeros"] == 1
    path = write_case(tmp_path / "big.h5", x=np.array([1.0]),
                      expected_0=np.array([2 ** 60 + 1], np.int64), got_0=np.array([2.0 ** 60]))
    assert outputs(path)[1][0]["scatter"]["worst"][0]["a"] == 1.0


def test_infinite_errors_are_named_in_plots(tmp_path):
    path = write_case(tmp_path / "inf.h5", expected_0=np.array([1.0, 1.0]),
                      got_0=np.array([1.0, np.inf]))
    o = outputs(path)[1][0]
    assert o["hist"]["nonfinite"] == 1 and any("inf" in row for row in o["heat"]["data"])


# ---- recorded tolerances and odd files ----

def recorded(tmp_path, got, **attrs):
    """The report's entry for one output, compared by the tolerances that the file itself records."""
    path = tmp_path / "tol.h5"
    with h5py.File(path, "w") as f:
        f["expected_0"] = np.ones(1)
        f["got_0"] = np.array([got])
        f.attrs.update(attrs)
    return report.build_report([str(path)])["files"][0]


def test_a_recorded_tolerance_of_zero_is_kept(tmp_path):
    entry = recorded(tmp_path, 1.0005, atol=np.array([0.0]), rtol="0")
    assert (entry["atol"], entry["rtol"]) == (0.0, 0.0) and not entry["tolerance_notes"]
    assert entry["outputs"][0]["metrics"]["mismatch"] == 1


@pytest.mark.parametrize("atol", ["tight", "1e999", "[" + "9" * 310 + "]"])
def test_a_tolerance_that_is_no_finite_number_is_replaced_and_named(tmp_path, atol):
    entry = recorded(tmp_path, 100.0, atol=atol, rtol=0.0)
    assert "not a finite number" in entry["tolerance_notes"][0]
    assert entry["outputs"][0]["metrics"]["mismatch"] == 1


def test_odd_files_still_render(tmp_path):
    path = tmp_path / "odd.h5"
    with h5py.File(path, "w") as f:
        f["x"] = np.array([1 + 0j])
        f["expected_0"] = f["got_0"] = np.ones(2)
        f.attrs["tags"] = np.array([b"x", b"y"])
        f.attrs["ref"] = h5py.Empty("f")
        f.attrs["input_order"] = '[["x"]]'
        f.create_dataset("got_1", data=np.ones(64), chunks=(8,), fletcher32=True)
        f["expected_1"] = np.ones(64)
    with open(path, "r+b") as raw:                 # damage got_1's first chunk
        at = raw.read().index(np.ones(8).tobytes())
        raw.seek(at)
        raw.write(np.zeros(8).tobytes())
    rep = report.build_report([str(path), str(path)], atol=0, rtol=0)
    entry = rep["files"][0]
    by_number = {o["index"]: o for o in entry["outputs"]}
    assert by_number[0]["metrics"]["mismatch"] == 0
    assert "could not be read" in by_number[1]["error"]
    assert entry["unread_inputs"] and rep["identical_inputs"] is None
    assert "%%" not in report.render_html(rep)


# ---- the H5Web viewer and its notices ----

@pytest.fixture
def bundle(tmp_path, monkeypatch):
    """A copy of the H5Web bundle that a test can damage."""
    source = report._h5web_bundle_dir()
    if source is None:
        pytest.skip("no H5Web bundle in this checkout")
    copy = tmp_path / "bundle"
    copy.mkdir()
    for name in ("h5web_bundle.js", "h5web_styles.css", "h5web.txt", "package-lock.json"):
        (copy / name).write_bytes((Path(source) / name).read_bytes())
    monkeypatch.setenv("KBOX_H5WEB_BUNDLE_DIR", str(copy))
    return copy


@pytest.fixture
def case(tmp_path):
    return write_case(tmp_path / "tiny.h5", expected_0=np.float32([1, 2, 3]), got_0=np.float32([1, 2, 3]))


def test_the_embedded_viewer_carries_its_notices(bundle, case):
    text = report.report_html([case], title="%%H5WEB_JS%% <b>")
    assert '<details id="third-party-notices"' in text
    assert html.escape((bundle / "h5web.txt").read_text()) in text
    assert "h5wasm license statement" in text and "Permission is hereby granted" in text
    assert "<title>%%H5WEB_JS%% &lt;b&gt;" in text       # inserted values are not expanded again

    without = report.report_html([case], embed_h5=False)
    assert "third-party-notices" not in without and "%%" not in without


def test_a_bundle_without_notices_is_not_embedded(case, tmp_path, monkeypatch):
    (tmp_path / "h5web_bundle.js").write_text("window.__h5bundle = {};")
    monkeypatch.setenv("KBOX_H5WEB_BUNDLE_DIR", str(tmp_path))
    text = report.report_html([case])
    assert "window.__h5bundle = {};" not in text and "third-party-notices" not in text


def test_incomplete_or_damaged_notices_keep_the_viewer_out(bundle, case):
    path, lock = bundle / "h5web.txt", bundle / "package-lock.json"
    notices = path.read_text()
    package = "Package zustand@5.0.8"
    cut = notices[:notices.index(package) + len(package) + 1]
    for text in ("", notices[:110], notices.replace("Package three@", "Package other@"), cut):
        path.write_text(text)
        assert "third-party-notices" not in report.report_html([case])
    path.write_bytes(b"\xff\xfe")
    assert "third-party-notices" not in report.report_html([case])
    path.write_text(notices)
    assert "third-party-notices" in report.report_html([case])
    lock.write_text("{")
    assert "third-party-notices" not in report.report_html([case])

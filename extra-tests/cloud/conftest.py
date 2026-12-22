"""The Modal studio's tests (studio/cloud): how it saves, stops, starts and holds its lease, without contacting Modal."""
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
CLOUD = HERE.parents[1] / "studio/cloud"
# Last on the path, because the root deploy.py and studio/cloud/deploy.py share a name and other suites import the
# root one. The tests here take the studio's from studio_deploy.py.
for _p in (HERE, CLOUD, HERE.parents[1] / "testing"):
    if str(_p) not in sys.path:
        sys.path.append(str(_p))

import persist  # noqa: E402  (the path above)


@pytest.fixture(autouse=True)
def every_file_by_its_name(monkeypatch):
    """Most tests look for a saved file under its own name on the Volume, so no save packs them unless the test asks for
    the archive. test_release_saves.py runs with the release's own setting."""
    monkeypatch.setattr(persist, "COMPACT_DEFAULT", False)


@pytest.fixture()
def app(monkeypatch):
    """studio/cloud/app.py, imported as the Modal container imports it, with no image build."""
    modal = pytest.importorskip("modal")
    monkeypatch.setattr(modal, "is_local", lambda: False)
    import app as studio_app
    return studio_app

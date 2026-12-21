"""The defaults that this repository chooses for a self-hosted studio, which may run on any machine and for any number
of people: it offers no CUDA release of the machine unless its owner asks, and its service makes every file private.
A test in this file fails when a change drops one of this repository's own choices."""
import kernelgod
import pytest


def test_a_self_hosted_serve_offers_no_cuda_release_of_the_machine_its_owner_did_not_name(tmp_path, monkeypatch):
    """The serve compiles with the release's own toolkit and the older ones KG_CUDA_ROOTS names, never with the
    machine's /usr/local/cuda-X.Y, which a person's serve would run under its jail, unless the owner asks for them."""
    from rsi_core import toolkit
    monkeypatch.setenv("KG_HOME", str(tmp_path))
    for owner, want in ((None, "1"), ("0", "0")):
        monkeypatch.delenv(toolkit.ROOTS_ONLY_ENV, raising=False)
        if owner is not None:
            monkeypatch.setenv(toolkit.ROOTS_ONLY_ENV, owner)
        env = kernelgod.child_env(tmp_path / "current", {"cpu_only": True}, ports={})
        assert env[toolkit.ROOTS_ONLY_ENV] == want
    older = [r for r in toolkit.FRONTENDS if toolkit.numeric_version(r) < toolkit.numeric_version(toolkit.RELEASE)]
    if not older or toolkit.EPOCH is not None:
        pytest.skip("this tree's toolkit offers no older release")
    monkeypatch.delenv(toolkit.ROOTS_ENV, raising=False)
    monkeypatch.setenv(toolkit.ROOTS_ONLY_ENV, "1")
    assert toolkit.named_frontends() == {}
    with pytest.raises(toolkit.FrontendRefused, match="is not set up on this server"):
        toolkit.frontend_root(older[0])


def test_the_unit_makes_every_file_private():
    lines = kernelgod.unit_text().splitlines()
    assert "UMask=0077" in lines[lines.index("[Service]"):lines.index("[Install]")]

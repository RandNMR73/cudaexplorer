"""studio/gateway's tests: the gateway's folder, this one, the self-host tests' helpers and testing/ on the import path,
the tests this computer can't run skipped with a reason, and files a test writes kept private."""
import os
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
# linux_only is a helper of the self-host tests, and module_clock lies in testing/
for _p in (ROOT / "testing", ROOT / "studio/gateway", HERE.parent / "selfhost", HERE):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import linux_only                                 # noqa: E402  (the path above)

# the tests in test_proxy.py that need Linux
LINUX_TESTS = {
    "test_start_sh_hands_the_actor_key_to_the_lineinfo_backend",
    "test_gateway_pid_discovers_only_this_checkout",
    "test_the_right_token_with_a_wrong_digest_answers_like_an_unknown_path",
    "test_a_join_the_gateway_could_not_hand_to_the_door_uses_up_no_try",
    "test_wrong_basic_logins_sent_at_once_are_held_as_a_sequence",
    "test_one_address_failing_never_holds_another",
    "test_people_sign_up_with_one_invite_and_sign_in_with_their_passwords_through_the_gateway",
    "test_with_the_preview_on_a_gate_the_door_does_not_answer_is_a_503_too",
    "test_one_accounts_requests_in_flight_are_capped_whatever_its_sessions_and_addresses",
}


def pytest_configure(config):
    linux_only.register(config)


def pytest_collection_modifyitems(config, items):
    """The Linux tests are skipped on macOS (linux_only.py). test_kg_edge_parity.py is skipped in a checkout without
    kg-edge, which only `make kg-edge` builds and which every test in that file runs."""
    # the hook gets the whole run's tests, so each rule names this folder's
    ours = [item for item in items if HERE in item.path.parents]
    for item in ours:
        if getattr(item, "originalname", None) in LINUX_TESTS:
            item.add_marker(pytest.mark.linux)
        kg_edge = getattr(item.module, "KG_EDGE_RELEASE", None)
        if kg_edge is not None and not kg_edge.is_file():
            item.add_marker(pytest.mark.skip(reason="needs kg-edge: run make kg-edge"))
    linux_only.skip_on_macos(ours)


@pytest.fixture(autouse=True)
def _private_files():
    """Files a test writes are its user's alone, as setup.sh writes gateway.env and key.pem, so the gateway reads them
    with no WARNING (proxy.py _read_secret, kg-edge config.rs read_secret_file) and a test that counts the gateway's
    stderr lines counts only its own. A test that needs a wider mode sets it with chmod. A subprocess inherits this
    umask, so a test that asserts a mode setup.sh or start.sh sets must run it under umask 022."""
    old = os.umask(0o077)
    try:
        yield
    finally:
        os.umask(old)

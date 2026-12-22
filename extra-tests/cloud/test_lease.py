import threading

from lease import Lease, LeaseLost

import pytest


class FakeDict:
    def __init__(self):
        self.d, self.lock = {}, threading.Lock()

    def get(self, k, default=None):
        with self.lock:
            return self.d.get(k, default)

    def put(self, k, v, skip_if_exists=False):
        with self.lock:
            if skip_if_exists and k in self.d:
                return False
            self.d[k] = v
            return True

    def pop(self, k, *default):            # Modal's: a default, else KeyError
        with self.lock:
            return self.d.pop(k, *default)

    def keys(self):
        with self.lock:
            return list(self.d)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class ForgetfulDict(FakeDict):
    """Modal's Dict drops an entry that nobody read or wrote for 7 days."""
    WEEK = 7 * 86400

    def __init__(self, clock):
        super().__init__()
        self.clock, self.used = clock, {}

    def _forget(self, k):
        if k in self.d and self.clock() - self.used[k] > self.WEEK:
            del self.d[k]

    def get(self, k, default=None):
        self._forget(k)
        if k in self.d:
            self.used[k] = self.clock()
        return super().get(k, default)

    def put(self, k, v, skip_if_exists=False):
        self._forget(k)
        done = super().put(k, v, skip_if_exists)
        if done:
            self.used[k] = self.clock()
        return done


def test_a_studio_that_runs_for_weeks_keeps_its_lease():
    c = Clock()
    s = ForgetfulDict(c)
    for i in range(5):                               # a studio on its fifth container
        a = Lease(s, f"A{i}", clock=c)
        assert a.try_acquire() is None
        if i < 4:
            a.release()
    for _ in range(9 * 24 * 6):                      # nine days, a beat every ten minutes here
        c.t += 600
        assert a.beat()
    assert Lease(s, "B", clock=c).try_acquire() == "A4" and a.still_held()


def test_a_lost_hint_never_makes_a_new_holder_that_is_fenced_at_once():
    s, c = FakeDict(), Clock()
    s.put("lease_n", 1)                              # an old hint, and the grant after it was forgotten
    s.put("lease:1", {"holder": "old", "ts": 0, "released": True})
    s.put("lease:3", {"holder": "A", "ts": c()})
    b = Lease(s, "B", clock=c)
    assert b.try_acquire() == "a newer holder" and not b.still_held()
    assert b.try_acquire() == "A"
    c.t += 100                                       # A is gone
    assert b.try_acquire() is None and b.n == 4 and b.still_held() and not b.lost()


def test_a_lease_whose_hint_and_first_grants_are_gone_is_still_found():
    """An older release wrote the hint only at its start, so after 7 days nothing but its own grant is left."""
    s, c = FakeDict(), Clock()
    s.put("lease:57", {"holder": "A", "ts": c()})
    b = Lease(s, "B", clock=c)
    assert b.try_acquire() == "A" and not b.still_held()
    c.t += 100
    assert b.try_acquire() is None and b.n == 58 and s.get("lease_n") == 58


def test_one_writer_at_a_time_and_a_release_hands_over_at_once():
    s, c = FakeDict(), Clock()
    a, b = Lease(s, "A", clock=c), Lease(s, "B", clock=c)
    assert a.try_acquire() is None and a.still_held()
    assert b.try_acquire() == "A"                    # held and fresh
    a.release()
    assert b.try_acquire() is None and b.still_held() and not a.still_held()
    assert not a.beat()                              # A writes nothing any more


def test_a_stale_lease_goes_to_exactly_one_of_many_contenders():
    s, c = FakeDict(), Clock()
    old = Lease(s, "OLD", clock=c)
    old.try_acquire()
    c.t += 100                                       # its heartbeat stopped
    won, start = [], threading.Barrier(16)
    contenders = [Lease(s, f"C{i}", clock=c) for i in range(16)]

    def go(lease):
        start.wait()
        if lease.try_acquire() is None:
            won.append(lease.me)
    th = [threading.Thread(target=go, args=(x,)) for x in contenders]
    for t in th:
        t.start()
    for t in th:
        t.join()
    assert len(won) == 1
    assert [x.still_held() for x in contenders].count(True) == 1
    assert not old.still_held() and not old.beat()


def test_a_beating_holder_is_never_taken_over():
    s, c = FakeDict(), Clock()
    a, b = Lease(s, "A", clock=c), Lease(s, "B", clock=c)
    a.try_acquire()
    for _ in range(10):
        c.t += 15                                    # beats every 15 s, stale after 45
        assert a.beat() and a.still_held()
        assert b.try_acquire() == "A"


def test_acquire_gives_up_with_the_holder_named():
    s, c = FakeDict(), Clock()
    Lease(s, "A", clock=c).try_acquire()

    def sleep(dt):
        c.t += dt
    with pytest.raises(LeaseLost, match="held by A"):
        Lease(s, "B", clock=c, stale_s=1e9).acquire(wait_s=5, sleep=sleep)


def test_a_stale_low_hint_never_grants_an_old_number_again():
    s, c = FakeDict(), Clock()
    for i in range(20):
        x = Lease(s, f"X{i}", clock=c)
        assert x.try_acquire() is None
        x.release()
    s.put("lease_n", 1)                              # a delayed, stale hint
    y = Lease(s, "Y", clock=c)
    assert y.try_acquire() is None and y.n == 21


def test_a_holder_whose_beats_stopped_landing_does_not_write():
    s, c = FakeDict(), Clock()
    a = Lease(s, "A", clock=c)
    a.try_acquire()
    assert a.still_held()
    c.t += 30                                        # no beat landed for 30 s
    assert not a.still_held() and not a.lost()       # late, not lost
    assert a.beat() and a.still_held()               # a beat lands again


def test_an_old_holder_stays_fenced_after_many_later_grants():
    s, c = FakeDict(), Clock()
    old = Lease(s, "OLD", clock=c)
    old.try_acquire()
    for i in range(20):
        c.t += 100
        Lease(s, f"N{i}", clock=c).try_acquire()
    assert not old.still_held() and not old.beat()


def test_a_grant_records_whom_it_replaced_released_or_left_stale():
    s, c = FakeDict(), Clock()
    a = Lease(s, "A", clock=c)
    assert a.try_acquire() is None and a.predecessor == (0, None)     # the first grant ever
    a.extra = {"saved_at": 990.0}
    c.t += 10
    assert a.beat()
    c.t += 100                                       # A was killed: no release, no beat
    b = Lease(s, "B", clock=c)
    assert b.try_acquire() is None
    n, rec = b.predecessor
    assert n == 1 and rec == {"holder": "A", "ts": 1010.0, "saved_at": 990.0}
    b.extra = {"saved_at": 1105.0}
    b.release({"final_save": "ok"})
    cc = Lease(s, "C", clock=c)
    assert cc.try_acquire() is None
    n, rec = cc.predecessor
    assert n == 2 and rec["released"] and rec["final_save"] == "ok" and rec["saved_at"] == 1105.0
    assert rec["holder"] == "B"


def test_extras_cannot_overwrite_the_lease_fields():
    s, c = FakeDict(), Clock()
    a = Lease(s, "A", clock=c)
    a.try_acquire()
    a.extra = {"holder": "X", "ts": 0, "released": True, "saved_at": 5.0}
    assert a.beat()
    assert s.get("lease:1") == {"holder": "A", "ts": 1000.0, "saved_at": 5.0}
    assert Lease(s, "B", clock=c).try_acquire() == "A", "a beat never reads as a release"
    a.release({"released": False, "final_save": "ok"})
    assert s.get("lease:1")["released"] is True and s.get("lease:1")["holder"] == "A"


def test_a_grant_repeats_the_losses_that_the_record_before_it_tells_of():
    """A container that is killed before its first beat must not hide them from the next one."""
    s, c = FakeDict(), Clock()
    a, b = Lease(s, "A", clock=c), Lease(s, "B", clock=c)
    assert a.try_acquire() is None
    losses = [{"at": 900.0, "restored_save_at": 800.0}]
    a.extra = {"saved_at": 990.0, "unclean_restarts": losses}
    a.release({"final_save": "ok"})
    assert b.try_acquire() is None
    assert s.get("lease:2") == {"holder": "B", "ts": 1000.0, "saved_at": 990.0, "unclean_restarts": losses}


def test_a_beat_in_flight_never_lands_over_the_release():
    gate, in_put = threading.Event(), threading.Event()

    class SlowDict(FakeDict):
        def put(self, k, v, skip_if_exists=False):
            if isinstance(v, dict) and not v.get("released") and v.get("saved_at") == "beat":
                in_put.set()
                assert gate.wait(10)
            return super().put(k, v, skip_if_exists)

    s, c = SlowDict(), Clock()
    a = Lease(s, "A", clock=c)
    assert a.try_acquire() is None
    a.extra = {"saved_at": "beat"}
    beat = threading.Thread(target=a.beat)
    beat.start()
    assert in_put.wait(10)                           # the beat is inside its put
    rel = threading.Thread(target=a.release, args=({"final_save": "ok"},))
    rel.start()
    rel.join(0.3)
    gate.set()
    beat.join(10)
    rel.join(10)
    assert s.get("lease:1")["released"] is True and s.get("lease:1")["final_save"] == "ok"
    assert not a.beat() and s.get("lease:1")["released"] is True    # and none after it

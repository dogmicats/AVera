from server.ingest.copy_timing import TransferTiming, public_timing


def test_sparse_counter_estimate_excludes_pause_reconnect_and_disk():
    now = 0
    t = TransferTiming(clock=lambda: now)
    now = 5
    t.step("receiving", done=0, interval=0)
    for now, n in [(15, 30), (25, 60)]:
        t.step("receiving", done=n, interval=10)
    now = 35
    t.step("waiting_review")
    now = 85
    t.step("receiving", done=700, interval=0)
    now = 100
    t.step("receiving", done=745, interval=15)
    now = 110
    t.step("verifying")
    now = 116
    t.step("transferring", done=0, precision="bytes")
    now = 120
    t.step("checking")
    now = 125
    t.step("indexing")
    now = 128
    snap = t.snapshot()
    assert snap == {"elapsed_ms": 128000, "waiting_review_ms": 50000, "prepare_ms": 5000,
                    "receiving_ms": 55000, "observed_ms": 35000, "observed_bytes": 105,
                    "gaps": 1, "estimated": True, "verifying_ms": 6000, "transferring_ms": 4000,
                    "checking_ms": 5000, "indexing_ms": 3000}
    assert public_timing({**snap, "url": "hidden", "path": "hidden"}) == snap


def test_no_fabricated_rate_or_unsafe_duration():
    now = 10
    t = TransferTiming(clock=lambda: now)
    t.step("receiving", done=123, interval=0)
    now = 12
    t.step("receiving", done=300, interval=2)
    now = 70
    t.step("receiving", done=650, interval=5)
    now = 72
    t.step("receiving", done=0, interval=0)
    assert "observed_bytes" not in t.snapshot()
    assert t.snapshot()["gaps"] == 2
    for bad in (None, {}, {"elapsed_ms": True}, {"elapsed_ms": -2}, {"elapsed_ms": 2**80}):
        assert not public_timing(bad)

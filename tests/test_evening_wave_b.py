from server.media.streaming import CloudBlockCache


def test_short_probe_and_complete_head_tail_cache(tmp_path):
    source = tmp_path / "sample.mp4"
    block = 128 * 1024
    payload = bytes(range(256)) * (block * 3 // 256 + 100)
    source.write_bytes(payload)
    stat = source.stat()
    cache = CloudBlockCache(tmp_path / "cache", block_size=block)
    def read(start, length):
        return b"".join(cache.iter_range(source, len(payload), stat.st_mtime_ns, start, length))

    chunks = list(cache.iter_range(source, len(payload), stat.st_mtime_ns, 0, 65536))
    assert chunks == [payload[:65536]]
    assert cache.upstream_reads == 1 and not list(cache.cache_dir.rglob("*.bin"))
    assert read(0, block) == payload[:block]
    tail = block * 3
    assert read(tail, len(payload) - tail) == payload[tail:]
    reads = cache.upstream_reads
    assert read(1, 100) == payload[1:101]
    assert read(tail + 1, 100) == payload[tail + 1:tail + 101]
    assert cache.upstream_reads == reads and cache.cache_hits == 2
    assert read(block, len(payload) - block) == payload[block:]
    assert cache.upstream_reads == reads + 1 and cache.cache_hits == 3

"""Read a bounded prefix. Relocate a tail MP4 index in memory for non-seekable decoding."""
LIMIT = 4 * 1024**2


def _boxes(data, start, end):
    while start + 8 <= end:
        size = int.from_bytes(data[start:start+4], "big")
        header = 8
        if size == 1:
            size = int.from_bytes(data[start+8:start+16], "big")
            header = 16
        if size < header or start + header > end:
            break
        yield data[start+4:start+8], start, start + header, start + size
        start += size


def _relocate(index, shift, start, end, depth=0):
    if depth > 6:
        raise ValueError
    for tag, _, payload, stop in _boxes(index, start, end):
        if stop > end:
            raise ValueError
        if tag in (b"moov", b"trak", b"mdia", b"minf", b"stbl"):
            _relocate(index, shift, payload, stop, depth + 1)
        if tag in (b"stco", b"co64"):
            width = 4 if tag == b"stco" else 8
            n = int.from_bytes(index[payload+4:payload+8], "big")
            if payload + 8 + n * width != stop:
                raise ValueError
            for pos in range(payload + 8, stop, width):
                old = int.from_bytes(index[pos:pos+width], "big")
                index[pos:pos+width] = (old + shift).to_bytes(width, "big")


def read_sample(stream, busy):
    head = stream.read(LIMIT // 2)
    if head[4:8] != b"ftyp":
        return head
    for tag, pos, _, end in _boxes(head, 0, len(head)):
        if tag == b"moov":
            if end > len(head) and not busy():
                return head + stream.read(LIMIT - len(head))
            return head
        if tag != b"mdat":
            continue
        if end >= 2**50 or busy():
            return head
        if end < len(head):
            tail = head[end:] + stream.read(LIMIT - len(head))
        else:
            stream.seek(end)
            tail = stream.read(LIMIT - len(head))
        for kind, offset, _, stop in _boxes(tail, 0, len(tail)):
            if kind == b"moov" and stop <= len(tail):
                index = bytearray(tail[offset:stop])
                try:
                    _relocate(index, len(index), 0, len(index))
                except (ValueError, OverflowError):
                    return head
                return head[:pos] + index + head[pos:end]
        break
    return head

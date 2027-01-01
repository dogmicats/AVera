from pathlib import Path
import os
from types import SimpleNamespace

from server.ai.gallery import manifest
from server.media.cloud_guard import cloud_mount_matcher, is_path_on_cloud_mount


def test_batch_cloud_boundary_matches_live_guard():
    roots = ['/media/remote/', '/private/照片', 'Y:\\Media', '', '/']
    check = cloud_mount_matcher(roots)
    for ref in ('/media/remote','/media/remote/x','/media/remote2/test.jpg','/media',
                '  /MEDIA/REMOTE/ ', '/private/照片/a', 'Y:/Media/X', 'Y:\\media2',
                'https://host/t', '', None, Path('/media/remote/test')):
        assert check(ref) == is_path_on_cloud_mount(ref, roots)


def test_watched_summary_keeps_exact_parent_and_webp_guards(tmp_path):
    parent = tmp_path.resolve()
    ref = str(parent / 'image.jpg')
    key = manifest._key(ref)
    gen = b'k'*16
    cache = SimpleNamespace(root=parent, entries={}, revision=0)
    batch = manifest.Batch(cache, [])
    batch.directory = lambda _: (gen, True)
    stamp = (4, 32, 15, 1024, 19)
    cache.entries[key] = gen + manifest._STAMP.pack(*stamp, False)
    hint = batch.hint(ref, summary=True)
    assert str(hint[0]) == ref and hint[1] == stamp
    if os.name == 'posix':
        assert isinstance(hint[0], str)
    assert batch.hint(ref) == (Path(ref), stamp)
    assert manifest.Batch(cache, [str(parent)]).hint(ref, summary=True) is None
    batch.by_name.clear()
    batch.directory = lambda _: (gen, False)
    assert batch.hint(ref, summary=True) is None
    batch.by_name.clear()
    batch.directory = lambda _: (gen, True)
    cache.entries[key] = gen + manifest._STAMP.pack(*stamp, True)
    assert batch.hint(ref, summary=True) == (Path(ref).with_suffix('.webp'), stamp)
    cache.entries[key] = b'X'*16 + manifest._STAMP.pack(*stamp, False)
    assert batch.hint(ref, summary=True) is None

"""Several sprites made at the same moment in a folder that has no .gridiron yet."""
import threading
from pathlib import Path

import pytest

from gridiron import api, store


def test_many_sprites_at_once_in_a_new_folder(tmp_path):
    problems = []
    for turn in range(40):
        folder = tmp_path / str(turn)
        folder.mkdir()
        start = threading.Barrier(8)

        def make(n):
            start.wait()
            try:
                api.create(folder / f"s{n}.json", 8, 8)
            except Exception as e:
                problems.append(repr(e))

        threads = [threading.Thread(target=make, args=(n,)) for n in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert not problems
        assert len(list(folder.glob("*.json"))) == 8
        assert (folder / ".gridiron" / ".gitignore").read_bytes() == b"*\n"


@pytest.mark.parametrize("raw, plain", [
    ("\\\\?\\C:\\art\\a.json", "C:\\art\\a.json"),
    ("\\\\?\\UNC\\host\\art", "\\\\host\\art"),
    ("C:\\art", "C:\\art"),
])
def test_windows_prefix_is_not_a_link(raw, plain):
    class Fake:
        def resolve(self):
            return raw

    assert store.real(Fake()) == Path(plain)


def test_a_real_link_is_still_refused(tmp_path):
    (tmp_path / "elsewhere").mkdir()
    (tmp_path / "art").mkdir()
    try:
        (tmp_path / "art" / ".gridiron").symlink_to(tmp_path / "elsewhere", target_is_directory=True)
    except OSError:
        pytest.skip("links are not allowed here")
    with pytest.raises(store.GridError, match="link"):
        api.create(Path(tmp_path / "art" / "a.json"), 8, 8)

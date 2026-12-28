import itertools
import json

import pytest

from gridiron import store


@pytest.fixture(autouse=True)
def no_codes(monkeypatch):
    """Most tests are about something else. The rule itself is tested with it switched back on."""
    monkeypatch.setattr(store, "CODES_NEEDED", False)


def latest_codes(path, count=1):
    """What an agent would read in the pictures. Only digests are stored, so tests have to search for them."""
    wanted = [c["code"] for c in json.loads((store.cache_dir(path) / "seen.json").read_text())[-count:]]
    found = {}
    for letters in itertools.product(store.ALPHABET, repeat=4):
        digest = store._digest(path, "".join(letters))
        if digest in wanted:
            found[digest] = "".join(letters)
            if len(found) == len(set(wanted)):
                return [found[w] for w in wanted]
    raise AssertionError("no such code")


def latest_code(path):
    return latest_codes(path)[0]

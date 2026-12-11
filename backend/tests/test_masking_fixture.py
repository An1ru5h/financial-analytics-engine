"""The fixture the frontend's masking test runs on is current: built from the
server's masking rules as they are now (scripts/build_masking_fixture.py)."""
import json

from scripts.build_masking_fixture import OUT, build


def test_browser_masking_fixture_is_current():
    for name, body in build().items():
        with open(OUT / name, encoding="utf-8", newline="") as f:
            on_disk = f.read()
        if isinstance(body, str):
            assert on_disk == body, f"{name} is stale: re-run scripts/build_masking_fixture.py"
        else:
            assert json.loads(on_disk) == json.loads(json.dumps(body)), \
                f"{name} is stale: re-run scripts/build_masking_fixture.py"

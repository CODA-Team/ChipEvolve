import json

import pytest


@pytest.fixture
def local_deployment(tmp_path):
    state = tmp_path / "state"
    checkout = tmp_path / "checkout"
    config = tmp_path / "local.json"
    config.write_text(
        json.dumps({"state_root": str(state), "kernel_url": "http://kernel"})
    )
    for key in ("baseline", "candidate"):
        path = state / "experiments" / "ibex" / key / "result.json"
        path.parent.mkdir(parents=True)
        path.write_text("{}")
    return config, state, checkout

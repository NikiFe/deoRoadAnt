"""Shared fixtures. Tests run against the real processed data in data/processed (built by the pipeline)."""

from __future__ import annotations

import pytest

from deoroadant.config import PROCESSED

needs_data = pytest.mark.skipif(not (PROCESSED / "web" / "facts.json").exists(), reason="processed data not built")


@pytest.fixture(scope="session")
def data():
    from deoroadant.service.data import Data

    return Data()


@pytest.fixture(scope="session")
def perception():
    from deoroadant.service.perception import Perception

    return Perception()


@pytest.fixture(scope="session")
def router(data, perception):
    from deoroadant.service.router import Router

    return Router(data, perception)


def text_of(answer) -> str:
    """Answer as plain text with checked numbers in brackets."""
    j = answer.to_json()
    return "".join(s if isinstance(s, str) else f"[{s['num']}]" for s in j["segs"])

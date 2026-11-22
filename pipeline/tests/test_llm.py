"""Checking of language model answers: every number must point at the prepared context (no API calls)."""

from __future__ import annotations

from deoroadant.service.llm import _check, _resolve


CTX = {"selected": {"traffic": {"aadt_section": 18885, "heavy_share": 3.4}, "scores": {"pohoda": 29}},
       "mentioned": [{"scores": {"klid": 63}}]}


def test_resolve_paths():
    assert _resolve(CTX, "selected.traffic.aadt_section") == 18885
    assert _resolve(CTX, "mentioned.0.scores.klid") == 63
    assert _resolve(CTX, "mentioned.5.scores.klid") is None
    assert _resolve(CTX, "selected.nope") is None


def test_check_accepts_rounding_and_czech_format():
    assert _check("19 000", 18885)
    assert _check("18 885 vozidel", 18885)
    assert _check("3,4 %", 3.4)
    assert _check("29", 29)


def test_check_rejects_wrong_or_missing_numbers():
    assert not _check("25 000", 18885)
    assert not _check("hodně", 18885)
    assert not _check("29", None)
    assert not _check("1", True)


def test_render_marks_unverified_numbers(data):
    from deoroadant.service.llm import Assistant

    a = Assistant.__new__(Assistant)
    a.d = data
    out = {"parts": [{"text": "Jezdí tu ", "ref": ""}, {"text": "19 000", "ref": "selected.traffic.aadt_section"},
                     {"text": " aut a ", "ref": ""}, {"text": "99", "ref": "selected.scores.pohoda"}],
           "streets": [], "general_knowledge": False}
    ans = a._render(out, CTX, [], None).to_json()
    pills = [s["num"] for s in ans["segs"] if not isinstance(s, str)]
    assert pills == ["19 000"] or pills == ["19 000"]
    assert ans["note"] and "rezervou" in ans["note"]
    assert ans["engine"] == "ai"

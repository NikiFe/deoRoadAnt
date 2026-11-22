"""Scenario impacts on a synthetic simulation result (no backend needed)."""

from __future__ import annotations

import pytest

from deoroadant.service.text import Answer

from .conftest import needs_data, text_of

pytestmark = needs_data


@pytest.fixture(scope="module")
def scen(data, perception):
    from deoroadant.service.scenario import Scenarios

    return Scenarios(data, perception)


def fake_sim(data, closed_street: str, more_street: str, less_street: str) -> dict:
    c = data.streets[closed_street]
    m = data.streets[more_street]
    l_ = data.streets[less_street]
    edges = [{"id": i, "base": 5000.0, "new": 0.0, "truck_base": 200.0, "truck_new": 0.0, "closed": True}
             for i in c.edges]
    edges += [{"id": m.rep, "base": 4000.0, "new": 9000.0, "truck_base": 100.0, "truck_new": 400.0, "closed": False}]
    edges += [{"id": l_.rep, "base": 6000.0, "new": 3000.0, "truck_base": 150.0, "truck_new": 60.0, "closed": False}]
    return {"edges": edges, "vehicle_km_base": 1e6, "vehicle_km_new": 1.01e6, "vehicle_hours_base": 5e4,
            "vehicle_hours_new": 5.2e4, "trips_shifted": 1500.0, "trips_unserved": 0.0, "trips_slower": 39000.0,
            "avg_delay_min": 1.2, "seconds": 9.0}


def test_impacts_rank_streets_and_skip_the_closed_one(scen, data):
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": data.streets["Pražská"].edges}]
    r = scen._impacts(sim, items, set(items[0]["ids"]), set())
    assert [x["name"] for x in r["more"]] == ["Na Šibeníku"]
    assert [x["name"] for x in r["less"]] == ["Erenburgova"]
    assert all(x["name"] != "Pražská" for x in r["more"] + r["less"])
    assert r["totals"]["trips_slower"] == 39000.0


def test_summary_wording(scen, data):
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": data.streets["Pražská"].edges}]
    r = scen._impacts(sim, items, set(items[0]["ids"]), set())
    a = Answer(segs=r["summary"]["segs"])
    t = text_of(a)
    assert t.startswith("Když se uzavře Pražská, nejvíc aut se podle simulace přesune sem: Na Šibeníku [+5")
    assert "[39 000 jízd]" in t and "[1,2 min]" in t and "[1 500 jízd]" in t
    assert "\u2014" not in t and "\u2013" not in t and ".." not in t


def test_summary_says_how_much_of_the_closed_road_the_detours_carry(scen, data):
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": data.streets["Pražská"].edges}]
    low = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova") | {"placed_share": 0.47}
    t = text_of(Answer(segs=scen._impacts(low, items, set(items[0]["ids"]), set())["summary"]["segs"]))
    assert "rozdělila [47 %] aut" in t
    full = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova") | {"placed_share": 0.93}
    t = text_of(Answer(segs=scen._impacts(full, items, set(items[0]["ids"]), set())["summary"]["segs"]))
    assert "rozdělila" not in t


def test_truck_load_per_administrator(scen, data):
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    items = [{"kind": "pruh", "name": "Pražská", "ids": data.streets["Pražská"].edges}]
    r = scen._impacts(sim, items, set(), set(items[0]["ids"]))
    admins = {w["administrator"] for w in r["wear"]}
    assert admins and admins <= {"ŘSD", "SSOK (Olomoucký kraj)", "město Olomouc", "neurčeno"}
    assert all(abs(w["truck_km_delta"]) >= 10 for w in r["wear"])
    assert "zúží na jeden pruh Pražská" in text_of(Answer(segs=r["summary"]["segs"]))


def test_junction_stub_does_not_speak_for_the_street(scen, data):
    """A few metres of turning lane can swing to zero; the street row must come from a real stretch."""
    st = next(s for s in data.streets.values()
              if s.name not in ("Pražská", "Na Šibeníku", "Erenburgova")
              and any((data.edges[i].get("length_m") or 0) < 15 for i in s.edges)
              and any((data.edges[i].get("length_m") or 0) >= 100 for i in s.edges))
    stub = next(i for i in st.edges if (data.edges[i].get("length_m") or 0) < 15)
    long_ = next(i for i in st.edges if (data.edges[i].get("length_m") or 0) >= 100)
    closed = data.streets["Pražská"]
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    sim["edges"] += [{"id": stub, "base": 1600.0, "new": 0.0, "truck_base": 0.0, "truck_new": 0.0, "closed": False},
                     {"id": long_, "base": 5000.0, "new": 4600.0, "truck_base": 0.0, "truck_new": 0.0, "closed": False}]
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": closed.edges}]
    r = scen._impacts(sim, items, set(closed.edges), set())
    row = next(x for x in r["more"] + r["less"] if x["edges"] == st.edges)
    assert row["edge_id"] == long_ and row["delta"] == -400.0
    assert "long" not in row and row["elsewhere"] is None


@pytest.mark.parametrize("gain,expected", [(800.0, 800.0), (150.0, None)])
def test_street_that_loses_here_and_gains_there(scen, data, gain, expected):
    """A street emptied at one junction may fill up further on; the row says so when it matters."""
    st = next(s for s in data.streets.values()
              if s.name not in ("Pražská", "Na Šibeníku", "Erenburgova")
              and sum((data.edges[i].get("length_m") or 0) >= 60 for i in s.edges) >= 2)
    a, b = [i for i in st.edges if (data.edges[i].get("length_m") or 0) >= 60][:2]
    closed = data.streets["Pražská"]
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    sim["edges"] += [{"id": a, "base": 1500.0, "new": 0.0, "truck_base": 0.0, "truck_new": 0.0, "closed": False},
                     {"id": b, "base": 1000.0, "new": 1000.0 + gain, "truck_base": 0.0, "truck_new": 0.0, "closed": False}]
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": closed.edges}]
    r = scen._impacts(sim, items, set(closed.edges), set())
    row = next(x for x in r["less"] if x["edges"] == st.edges)
    assert row["delta"] == -1500.0 and row["elsewhere"] == expected


def test_name_variants_merge():
    from deoroadant.service.scenario import _canon

    assert _canon("Selské nám.") == _canon("Selské náměstí")
    assert _canon("tř. Míru") == _canon("třída Míru")
    assert _canon("Pražská") != _canon("Praha")


def test_model_estimates_are_rounded_in_the_summary(scen, data):
    """Two significant digits, like every other model estimate: "1 500 jízd", not "1 529 jízd"."""
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    sim["trips_unserved"] = 1529.0
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": data.streets["Pražská"].edges}]
    r = scen._impacts(sim, items, set(items[0]["ids"]), set())
    t = text_of(Answer(segs=r["summary"]["segs"]))
    assert "[1\u00a0500 jízd]" in t and "529" not in t


def test_one_spelling_per_street_in_every_list(scen, data):
    """'Selské nám.' and 'Selské náměstí' are one square: one row, one name, in traffic and perception alike."""
    from deoroadant.service.scenario import _canon

    variants = [s for s in data.streets.values() if _canon(s.name) == _canon("Selské náměstí")]
    assert len({s.name for s in variants}) >= 2  # the map really spells it two ways
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    for s in variants:
        sim["edges"] += [{"id": i, "base": 4000.0, "new": 9000.0, "truck_base": 0.0, "truck_new": 0.0, "closed": False}
                         for i in s.edges]
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": data.streets["Pražská"].edges}]
    r = scen._impacts(sim, items, set(items[0]["ids"]), set())
    names = [x["name"] for x in r["more"] + r["perception"] if _canon(x["name"]) == _canon("Selské náměstí")]
    assert len(names) == 2 and set(names) == {"Selské náměstí"}  # one traffic row and one perception row


def test_summary_warns_when_a_detour_is_closed_today(scen, data, monkeypatch):
    """The simulation models a normal day; a detour street closed today must not go unmentioned."""
    target = data.streets["Na Šibeníku"]
    monkeypatch.setattr(scen.d, "closures_on", lambda st: [{"typ": "uplna", "do": "2026-11-30", "misto": st.name}]
                        if st is not None and st.name == target.name else [])
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": data.streets["Pražská"].edges}]
    t = text_of(Answer(segs=scen._impacts(sim, items, set(items[0]["ids"]), set())["summary"]["segs"]))
    assert "Pozor, Na Šibeníku má teď úplnou uzavírku do 30." in t and "bez dnešních uzavírek" in t
    assert ".." not in t
    marks = scen._impacts(sim, items, set(items[0]["ids"]), set())["summary"]["marks"]
    assert marks and marks[0]["label"] == "Na Šibeníku\ndnes uzavřeno\ndo 30. 11." and marks[0]["kind"] == "closed"
    assert "aut za pracovní den" in t


def test_summary_warns_about_a_partial_closure_on_a_detour(scen, data, monkeypatch):
    """A detour down to one lane today takes fewer of the cars the simulation sends it: say so."""
    target = data.streets["Na Šibeníku"]
    monkeypatch.setattr(scen.d, "closures_on", lambda st: [{"typ": "castecna", "do": None, "misto": st.name}]
                        if st is not None and st.name == target.name else [])
    sim = fake_sim(data, "Pražská", "Na Šibeníku", "Erenburgova")
    items = [{"kind": "uzavirka", "name": "Pražská", "ids": data.streets["Pražská"].edges}]
    r = scen._impacts(sim, items, set(items[0]["ids"]), set())["summary"]
    t = text_of(Answer(segs=r["segs"]))
    assert "Pozor, Na Šibeníku má teď částečnou uzavírku." in t and "projede méně aut" in t
    assert r["marks"][0]["label"] == "Na Šibeníku\ndnes částečně uzavřeno"

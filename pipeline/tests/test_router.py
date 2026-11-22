"""Every fixed chat workflow on typical planner questions (no language model involved)."""

from __future__ import annotations

import datetime as dt
import re

import pytest

from .conftest import needs_data, text_of

pytestmark = needs_data


@pytest.fixture(scope="module")
def dob(data):
    return data.streets["Dobrovského"]


def ask(router, q, edge=None, score="pohoda"):
    return router.route(q, edge, score)


# ---------- street matching ----------
@pytest.mark.parametrize("q,name", [
    ("Zavři Pražskou na měsíc", "Pražská"),
    ("proč má Dobrovského nízkou pohodu", "Dobrovského"),
    ("kolik aut jezdí po Masarykově třídě", "Masarykova třída"),
    ("porovnej třídu Svobody a Masarykovu", "třída Svobody"),
    ("co ulice U Hradiska", "U Hradiska"),
])
def test_street_names_in_any_case(data, q, name):
    assert data.find_streets(q)[0].name == name


def test_everyday_words_are_not_streets(data):
    assert [s.name for s in data.find_streets("co kdyby tu bylo víc zeleně")] == []
    assert [s.name for s in data.find_streets("Šantovka")] == []


# ---------- closures and lane cuts ----------
def test_closure_draft_with_duration(router):
    a = ask(router, "Zavři Pražskou na měsíc")
    assert a.intent == "uzavirka" and a.draft["kind"] == "uzavirka" and a.draft["name"] == "Pražská"
    d0, d1 = dt.date.fromisoformat(a.draft["from"]), dt.date.fromisoformat(a.draft["to"])
    assert d0 == dt.date.today() + dt.timedelta(days=1) and (d1 - d0).days == 30
    assert len(a.draft["ids"]) > 10
    assert "aut" in text_of(a)
    # the one-day simulation ignores the length, and the answer says so
    assert "Na délce uzavírky výsledek nezáleží" in text_of(a)
    assert "délce" not in text_of(ask(router, "Zavři Pražskou"))


def test_closure_explicit_dates(router):
    a = ask(router, "uzavři tř. Svobody od 1. 12. do 15. 12.")
    assert a.draft["from"].endswith("-12-01") and a.draft["to"].endswith("-12-15")


def test_closure_of_selected_street(router, dob):
    a = ask(router, "zavři ji na týden", dob.rep)
    assert a.draft["name"] == "Dobrovského"
    d0, d1 = dt.date.fromisoformat(a.draft["from"]), dt.date.fromisoformat(a.draft["to"])
    assert (d1 - d0).days == 7


def test_closure_phrased_as_question(router):
    a = ask(router, "jak se změní doprava, když zavřu most na Masarykově")
    assert a.intent == "uzavirka" and a.draft["name"] == "Masarykova třída"


def test_lane_cut(router):
    a = ask(router, "Zúž Masarykovu na jeden pruh")
    assert a.intent == "pruh" and a.draft["kind"] == "pruh"


def test_closure_without_street_asks_for_one(router):
    a = ask(router, "zavři to celé na měsíc a uvidíme")
    assert a.draft is None and "ulic" in text_of(a)


def test_todays_closures(router, data):
    a = ask(router, "Jaké uzavírky dnes platí?")
    assert a.intent == "uzavirky_dnes"
    today = data.closures_today()
    restr = sum(1 for x in today if x["typ"] == "dopravni-omezeni")
    # closed roads and mere restrictions (parking, a sidewalk) are counted apart
    assert f"[{len(today) - restr} uzav" in text_of(a)
    if restr:
        assert f"[{restr} omezení]" in text_of(a)
    assert ".." not in text_of(a)


# ---------- what-if edits ----------
def test_lighting_whatif_never_lowers_safety(router):
    a = ask(router, "Co by udělalo víc světla na Dobrovského?")
    assert a.intent == "co_kdyby" and a.action["type"] == "whatif" and "lamps" in a.action["edits"]
    t = text_of(a)
    assert "bezpečí v noci" in t and "bezpečí v noci se zhorší" not in t


def test_greenery_whatif_on_selected_street(router, dob):
    a = ask(router, "co kdyby tu bylo víc zeleně", dob.rep)
    assert a.action["edge_id"] in dob.edges and "green" in a.action["edits"]
    assert "Dobrovského" in text_of(a)


def test_trees_raise_heat_comfort(router):
    a = ask(router, "vysaďme stromy na Pražské")
    t = text_of(a)
    assert re.search(r"chládek (se zlepší o \[\d+(,\d)? bod|se nezmění)", t), t


def test_whatif_states_changes_like_the_ranking(router):
    # one format for perception changes in every answer: "o 4,3 bodu", never whole scores beside tenths
    a = ask(router, "Co by udělalo víc zeleně na Dobrovského?")
    t = text_of(a)
    assert re.search(r"se (zlepší|zhorší) o \[\d+(,\d)? bod", t), t
    assert not re.search(r" z \[\d+\] na \[\d+\]\.", t.split("ukazuje")[1]), t


def test_speed_zone(router):
    a = ask(router, "zóna 30 km/h na Masarykově")
    assert a.intent == "co_kdyby" and "30 km/h" in text_of(a)


def test_citywide_whatif(router):
    a = ask(router, "co by udělalo víc světla?")
    assert a.intent == "co_kdyby" and "všech ulicích" in text_of(a)


def test_recommendation_lists_positive_gains(router):
    a = ask(router, "Kde by nejvíc pomohla zeleň?")
    assert a.intent == "doporuceni" and a.highlight
    gains = [s["num"] for s in a.to_json()["segs"] if not isinstance(s, str)]
    assert gains and all(g.startswith("+") for g in gains)


# ---------- explanations, numbers, rankings ----------
def test_explain_picks_score_from_question(router, dob):
    a = ask(router, "proč se tu lidi v noci bojí", dob.rep)
    assert a.action == {"type": "overview", "edge_id": dob.rep, "score": "bezpeci_noc"}


def test_traffic_numbers_include_census(router, data):
    a = ask(router, "Kolik aut jezdí po Pražské?")
    t = text_of(a)
    assert a.intent == "doprava" and "sčítání" in t and "Nákladní" in t
    assert "obou směrech" in t  # dual carriageway counted across the whole road


def test_traffic_ranking_without_street(router):
    a = ask(router, "kde je nejvíc aut")
    assert a.intent == "poradi" and len(a.highlight) > 20


@pytest.mark.parametrize("q,best", [("Které ulice jsou nejhlučnější?", False),
                                    ("top 3 nejbezpečnější ulice v noci", True)])
def test_score_ranking_order(router, q, best):
    a = ask(router, q)
    vals = [int(s["num"]) for s in a.to_json()["segs"] if not isinstance(s, str)]
    assert vals == sorted(vals, reverse=best)


def test_compare_two_streets(router):
    a = ask(router, "Porovnej Dobrovského a Masarykovu")
    t = text_of(a)
    assert a.intent == "porovnani" and "Dobrovského" in t and "Masarykova třída" in t and "Lépe vychází" in t


def test_compare_gap_matches_the_shown_scores(router):
    """39 and 32 on screen make a gap of 7, never "6,4" from the unrounded scores."""
    import re

    t = text_of(ask(router, "Porovnej ulice Pražská a Na Šibeníku"))
    shown = [int(x) for x in re.findall(r"pohodu \[(\d+)\]", t)]
    gap = re.search(r"o \[([\d,]+) bod", t).group(1)
    assert len(shown) == 2 and float(gap.replace(",", ".")) == abs(shown[0] - shown[1])


def test_administrator(router):
    a = ask(router, "Kdo spravuje Holickou?")
    assert a.intent == "spravce" and "SSOK" in text_of(a)
    city = ask(router, "kdo spravuje silnice ve městě")
    assert "ŘSD" in text_of(city) and "město Olomouc" in text_of(city)


def test_show_and_bare_name(router):
    assert ask(router, "ukaž Horní náměstí").action["type"] == "select"
    assert ask(router, "Litovelská").action["type"] == "select"


def test_help(router):
    assert ask(router, "ahoj, co umíš?").intent == "pomoc"


def test_unknown_goes_to_language_model(router):
    assert ask(router, "je Olomouc dobré město pro cyklisty?") is None


def test_answers_have_no_dashes_or_double_stops(router, dob):
    qs = ["Zavři Pražskou na měsíc", "Jaké uzavírky dnes platí?", "Kolik aut jezdí po Pražské?",
          "Které ulice jsou nejhlučnější?", "Kde by nejvíc pomohla zeleň?", "Porovnej Dobrovského a Masarykovu"]
    for q in qs:
        t = text_of(ask(router, q, dob.rep))
        assert "\u2014" not in t and "\u2013" not in t, q
        assert ".." not in t, q


def test_rankings_name_their_streets_on_the_map(router, data):
    """A ranked list highlights streets; each also gets a label on the map so the list can be matched."""
    a = ask(router, "Kde by nejvíc pomohla zeleň?")
    j = a.to_json()
    assert len(j["marks"]) >= 3 and all(m["edge_id"] in data.edges for m in j["marks"])
    # each label gives the change ("Křižíkova\n+3,1 bodu"; two streets that meet share one ring, a line each)
    assert all("+" in m["label"] for m in j["marks"])


def test_no_double_full_stop_after_a_date(router):
    """Dates end with their own full stop ("do 30. 11."); a sentence must not add a second one."""
    for q in ["Které uzavírky platí dnes?", "Jaké uzavírky jsou na Krapkově?", "Uzavírky na Selském náměstí"]:
        assert ".." not in text_of(ask(router, q)), q


def test_traffic_ranking_names_each_road_once(router):
    """The motorway's sections are one road: the busiest list never repeats a name."""
    a = ask(router, "Kde jezdí nejvíc aut?")
    text = text_of(a)
    names = [m["label"] for m in a.marks]
    assert text.count("Dálnice D35") <= 1 and len(names) == len(set(names))


@pytest.mark.parametrize("q", ["Které ulice jsou nejhlučnější?", "Kde by nejvíc pomohla zeleň?"])
def test_score_rankings_name_each_road_once(router, data, q):
    a = ask(router, q)
    names = [m["label"].split("\n")[0] for m in a.marks]
    assert names and len(names) == len(set(names)), names


def test_ranking_rings_stand_apart(router, data):
    """Two listed streets that meet must not share one ring on the map."""
    a = ask(router, "Kde by zeleň pomohla nejvíc?")
    pts = [data._mid(m["edge_id"]) for m in a.marks]
    for i in range(len(pts)):
        for j in range(i + 1, len(pts)):
            d = (((pts[i][0] - pts[j][0]) * 72.2) ** 2 + ((pts[i][1] - pts[j][1]) * 111.2) ** 2) ** 0.5
            assert d >= 0.25, (a.marks[i]["label"], a.marks[j]["label"], d)
    # every listed street is on the map, on its own ring or sharing one
    assert sum(m["label"].count("bod") for m in a.marks) == 5

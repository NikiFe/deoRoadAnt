from deoroadant.service.text import Answer, date_short, estimate, fmt0, fmt1, fold, plural, points

NBSP = " "


def test_numbers_use_czech_format():
    assert fmt0(12345) == f"12{NBSP}345"
    assert fmt1(3.64) == "3,6"
    assert fmt1(10.0) == "10"
    assert estimate(12237) == f"12{NBSP}000"
    assert estimate(87) == "87"
    assert estimate(945) == "950" and fmt0(2.5) == "3" and fmt1(1.25) == "1,3"  # halves up, like the web UI
    assert fmt0(-1600) == f"\u22121{NBSP}600" and fmt1(-1.24) == "\u22121,2"  # real minus, as in the UI


def test_plural_and_points():
    assert plural(1, "nehoda", "nehody", "nehod") == "nehoda"
    assert plural(3, "nehoda", "nehody", "nehod") == "nehody"
    assert plural(7, "nehoda", "nehody", "nehod") == "nehod"
    assert plural(2.5, "lampa", "lampy", "lamp") == "lampy"
    assert points(2) == "2 body"
    assert points(5) == "5 bodů"
    assert points(1.24) == "1,2 bodu"
    assert points(-3.0) == "3 body"
    # two significant digits: no reader weighs the 0,6 of 22,6
    assert points(22.6) == "23 bodů"
    assert points(-11.4) == "11 bodů"
    assert points(9.94) == "9,9 bodu"


def test_fold_and_dates():
    assert fold("Pražská Žižkovo náměstí") == "prazska zizkovo namesti"
    assert date_short("2026-11-30") == "30. 11."
    assert date_short(None) == ""


def test_answer_numbers_get_one_footnote_per_source():
    a = Answer().say("A ").num("1", "zdroj").say(" B ").num("2", "zdroj").num("3", "jiný")
    j = a.to_json()
    nums = [s for s in j["segs"] if not isinstance(s, str)]
    assert [n["src"] for n in nums] == [1, 1, 2]
    assert j["sources"] == ["zdroj", "jiný"]

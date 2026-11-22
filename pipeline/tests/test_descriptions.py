"""The street profiles' number check: only numbers from the street's own sheet survive."""

from deoroadant.features.descriptions import verify


SHEET = {
    "street": "Dvorská",
    "traffic": {"cars_per_weekday_max": 900, "heavy_share_pct": 0.5},
    "surroundings": {"lamps_per_100m": 8.6, "city_lamps_per_100m": 9.8, "greenery_within_50m_pct": 5},
    "accidents_2023_2026_within_25m": 5,
}


def profile(*texts, summary="Krátká ulice."):
    return {"summary": summary, "strengths": [{"text": t, "scores": ["klid"]} for t in texts], "weaknesses": []}


def test_units_and_years_in_field_names_count_as_known():
    out, dropped = verify({"1": profile("Lamp je 8,6 na 100 m", "5 nehod v letech 2023 až 2026 do 25 m")}, {"1": SHEET})
    assert dropped == 0 and len(out["1"]["strengths"]) == 2


def test_an_english_decimal_point_becomes_a_czech_comma():
    out, _ = verify({"1": profile("Lamp je 8.6 na 100 m proti 9.8 ve městě")}, {"1": SHEET})
    assert out["1"]["strengths"][0]["text"] == "Lamp je 8,6 na 100 m proti 9,8 ve městě"


def test_a_whole_number_written_with_its_decimal_is_the_same_number():
    out, dropped = verify({"1": profile("Zeleň pokrývá 5,0 % okolí")}, {"1": SHEET})
    assert dropped == 0


def test_a_number_the_sheet_does_not_have_drops_the_point_or_the_summary():
    out, dropped = verify({"1": profile("Jezdí tu 12 000 aut", summary="Ulice se 40 stromy.")}, {"1": SHEET})
    assert out["1"]["strengths"] == [] and out["1"]["summary"] == "" and dropped == 2


def test_known_slips_are_mended():
    out, _ = verify({"1": profile("Skoro žádné nákladní auty, podíl jen 0,5 %")}, {"1": SHEET})
    assert out["1"]["strengths"][0]["text"] == "Skoro žádná nákladní auta, podíl jen 0,5 %"


def test_bullets_end_without_a_full_stop_unless_it_closes_a_date():
    out, _ = verify({"1": profile("Málo zeleně.", "Uzavírka do 30. 11.")}, {"1": {**SHEET, "closures_today": [{"do": "30. 11."}]}})
    assert [p["text"] for p in out["1"]["strengths"]] == ["Málo zeleně", "Uzavírka do 30. 11."]


def test_spoken_amounts_take_a_noun_in_writing():
    out, _ = verify({"1": profile("Ulice s málo lampami a s málo zelení")}, {"1": SHEET})
    assert out["1"]["strengths"][0]["text"] == "Ulice s malým počtem lamp a s malým podílem zeleně"


def test_shown_like_the_rest_of_the_panel():
    sheet = {**SHEET, "traffic": {"cars_per_weekday_max": 17700}, "accidents_2023_2026_within_25m": 112}
    out, dropped = verify({"1": profile("Až 17 700 aut denně", "112 nehod v okolí", "Lamp je 8,6 lamp")}, {"1": sheet})
    assert dropped == 0
    assert [p["text"] for p in out["1"]["strengths"]] == [
        "Až 18 000 aut za pracovní den na nejrušnějším úseku", "112 nehod v okolí od roku 2023", "Lamp je 8,6 lampy"]


def test_an_accident_count_says_since_when():
    out, _ = verify({"1": profile("Málo lamp a 5 nehod")}, {"1": SHEET})
    assert out["1"]["strengths"][0]["text"] == "Málo lamp a 5 nehod od roku 2023"


def test_a_quoted_maximum_says_where():
    sheet = {**SHEET, "traffic": {"cars_per_weekday_max": 17700}}
    out, _ = verify({"1": profile("Až 17 700 aut denně a 5 nehod a z toho 2 s chodci")}, {"1": sheet | {"x": 2}})
    assert out["1"]["strengths"][0]["text"] == "Až 18 000 aut za pracovní den na nejrušnějším úseku a 5 nehod od roku 2023, z toho 2 s chodci"


def test_people_are_named_once_and_comparatives_compare():
    out, _ = verify({"1": profile("Lidé tu zmiňují lidi bez domova, skupiny a alkohol", "Lidé bez domova zmiňováni často",
                                  summary="Rušnější městská ulice.")}, {"1": SHEET})
    texts = [p["text"] for p in out["1"]["strengths"]]
    assert texts == ["Lidé tu zmiňují přítomnost lidí bez domova, skupiny a alkohol", "Lidé bez domova jsou zmiňováni často"]
    assert out["1"]["summary"] == "Rušná městská ulice."


def test_number_source_follows_its_words():
    from deoroadant.features.descriptions import number_sources

    srcs = {"2": ["traffic", "green"], "48": ["noise"], "700": ["traffic"]}
    texts = ["Jen do 700 aut a hluk 48 dB drží klid", "Otevřené nebe a zeleň jen 2 % nechávají ulici prohřát"]
    assert number_sources(texts, srcs) == {"700": "traffic", "48": "noise", "2": "green"}
    assert number_sources(["Nákladních aut je jen 2 %"], srcs) == {"2": "traffic"}


def test_reach_is_no_figure():
    from deoroadant.features.descriptions import number_sources

    srcs = {"100": ["people", "lamps"], "12,3": ["lamps"], "2023": ["accidents"], "4": ["accidents"]}
    texts = ["Lampy 12,3 na 100 m", "4 nehody od roku 2023", "Lidé do 100 m píšou o tmě", "V okolí 100 m chybí zeleň"]
    assert number_sources(texts, srcs) == {"12,3": "lamps", "4": "accidents"}


def test_no_double_up_to():
    from deoroadant.features.descriptions import _display

    assert _display("Jen 1 000 aut za pracovní den") == "Jen 1\u00a0000 aut za pracovní den na nejrušnějším úseku"
    assert _display("Provoz do 2 400 aut") == "Provoz do 2\u00a0400 aut na nejrušnějším úseku"


def test_ale_opens_its_clause():
    from deoroadant.features.descriptions import _display

    assert _display("Bezpečí drží živé okolí, nepřehledné přechody a provoz ale ubírají pohodu") == (
        "Bezpečí drží živé okolí, ale nepřehledné přechody a provoz ubírají pohodu")
    # a listing comma is no clause
    assert _display("Méně lamp, málo zeleně a nehody ale ubírají pohodu") == "Méně lamp, málo zeleně a nehody ale ubírají pohodu"
    # a new sentence may keep "ale" second, as Czech does
    assert _display("Slabý provoz drží klid. Lidé si ale stěžují na rychlou jízdu") == "Slabý provoz drží klid. Lidé si ale stěžují na rychlou jízdu"


def test_busiest_part_said_once():
    from deoroadant.features.descriptions import _display, _no_stop

    t = "Na nejrušnějším úseku jezdí až 16 000 aut za pracovní den"
    assert _display(t) == t.replace("16 000", "16\u00a0000")
    assert _no_stop("Lamp je 7,2 na 100 m, průměr je 9,8.") == "Lamp je 7,2 na 100 m, průměr je 9,8"
    assert _no_stop("Uzavírka platí do 30. 11.") == "Uzavírka platí do 30. 11."

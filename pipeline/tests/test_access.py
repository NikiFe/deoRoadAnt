"""Who may drive where, from the OSM access tags."""

from deoroadant.features.graph import mode_access


def test_bus_only_street_is_closed_to_cars():
    # Jeremenkova in front of the main station (OSM way 1353143596)
    bus = {"bus": "yes", "highway": "residential", "motor_vehicle": "permit", "motorcar": "no", "psv": "yes"}
    assert not mode_access(bus, "residential")["car_ok"]
    assert not mode_access({"highway": "residential", "motorcar": "no"}, "residential")["car_ok"]
    # "no entry except service" streets stay open to the people who live there
    for v in ("destination", "delivery"):
        assert mode_access({"highway": "residential", "motor_vehicle": v}, "residential")["car_ok"]
    assert mode_access({"highway": "residential", "access": "no", "motorcar": "yes"}, "residential")["car_ok"]
    assert not mode_access({"highway": "tertiary", "hgv": "permit"}, "tertiary")["truck_ok"]

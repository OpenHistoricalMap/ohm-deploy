"""Tests for scripts/dated_coastlines.py. Plain asserts, no pytest needed.

Run in the image:
  docker run --rm -v $PWD:/src -w /src ohm-coastline python3 tests/test_dated_coastlines.py
"""
import json
import os
import sqlite3
import subprocess
import sys
import tempfile

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "scripts"))
sys.path.insert(0, HERE)
import dated_coastlines as dc  # noqa: E402
from test_coastline_features import Osm  # noqa: E402

SCRIPT = os.path.join(HERE, "..", "scripts", "dated_coastlines.py")


def L(wid, first, last, start="", end=""):
    return dc.Line(wid, first, last, start, end)


def life_of(*lines):
    ls = {ln.id: ln for ln in lines}
    return ls, dc.lifetimes(ls)


def y(year):
    return (year, 1, 1)


# ---------------------------------------------------------------- lifetimes

def test_one_variant():
    # old 1937-2018 and new 2018- between nodes 1 and 2 (like w202021565 / w202021568)
    ls, life = life_of(L(1, 1, 2, "1937", "2018"), L(2, 1, 2, "2018"))
    assert life[1] == (y(1937), y(2018))
    assert life[2] == (y(2018), dc.MAX)
    assert dc.active_ids(ls, life, y(2026)) == [2]
    assert dc.active_ids(ls, life, y(1950)) == [1]
    assert dc.node_conflicts(ls, life) == []


def test_implicit_end():
    # the old way has no end_date: it ends when the new one starts
    ls, life = life_of(L(1, 1, 2, "1937"), L(2, 1, 2, "2018"))
    assert life[1] == (y(1937), y(2018))
    assert dc.active_ids(ls, life, y(2026)) == [2]
    assert dc.node_conflicts(ls, life) == []


def test_undated_old_coast():
    # undated old coast, dated new coast: the old one ends when the new one starts
    ls, life = life_of(L(1, 1, 2), L(2, 1, 2, "2018"))
    assert life[1] == (dc.MIN, y(2018))
    assert dc.active_ids(ls, life, y(2026)) == [2]
    assert dc.active_ids(ls, life, y(1900)) == [1]


def test_nested_ranges():
    # 1956- and 2008-2017 between the same nodes: the inner range wins for its years
    ls, life = life_of(L(1, 1, 2, "1956"), L(2, 1, 2, "2008", "2017"))
    assert life[1] == (y(1956), dc.MAX)
    assert dc.node_conflicts(ls, life) == []
    assert dc.active_ids(ls, life, y(2026)) == [1]


def test_fill_in_stages():
    # 2004 coast D -> C -> A; 2022 fills C -> B -> A; 2025 fills D -> B
    D, C, B, A = 10, 11, 12, 13
    ls, life = life_of(
        L(1, 9, D), L(2, D, C, "2004"), L(3, C, A, "2004"),
        L(4, C, B, "2022"), L(5, B, A, "2022"), L(6, D, B, "2025"), L(7, A, 14),
    )
    assert life[3] == (y(2004), y(2022))
    assert life[2] == (y(2004), y(2025))
    assert life[4] == (y(2022), y(2025))
    assert life[5] == (y(2022), dc.MAX)
    assert dc.node_conflicts(ls, life) == []
    assert dc.active_ids(ls, life, y(2010)) == [1, 2, 3, 7]
    assert dc.active_ids(ls, life, y(2023)) == [1, 2, 4, 5, 7]
    assert dc.active_ids(ls, life, y(2026)) == [1, 5, 6, 7]


def test_two_coasts_at_one_node():
    # same chain, but the old C -> A has end_date=2030: two coasts reach A in 2022
    D, C, B, A = 10, 11, 12, 13
    ls, life = life_of(
        L(2, D, C, "2004"), L(3, C, A, "2004", "2030"),
        L(4, C, B, "2022"), L(5, B, A, "2022"), L(6, D, B, "2025"),
    )
    found = [(n, label, t, ids) for n, label, t, ids in dc.node_conflicts(ls, life)]
    assert (A, "end", y(2022), [3, 5]) in found, found


def test_dates_that_cross():
    # 1900-1960 and 1950- leave the same node: both active from 1950 to 1960
    ls, life = life_of(L(1, 1, 2, "1900", "1960"), L(2, 1, 3, "1950"))
    found = dc.node_conflicts(ls, life)
    assert found == [(1, "start", y(1950), [1, 2])], found


def test_bad_dates_are_ignored():
    # a wrong end_date is ignored: the old way ends when the new one starts, as with no end_date
    ls, life = life_of(L(1, 1, 2, "1937", "19xx"), L(2, 1, 2, "2018"))
    assert life[1] == (y(1937), y(2018))
    # start after end: both dropped, the way acts as undated
    ls, life = life_of(L(1, 1, 2, "2020", "1990"))
    assert life[1] == (dc.MIN, dc.MAX) and not ls[1].dated


def test_undated_only():
    # no dates: nothing changes, every way is active, no date issue
    ls, life = life_of(L(1, 1, 2), L(2, 2, 3), L(3, 3, 1))
    assert dc.active_ids(ls, life, y(2026)) == [1, 2, 3]
    assert dc.node_conflicts(ls, life) == []


# ---------------------------------------------------------------- bubbles

def bubbles_of(lines, coords):
    ls = {ln.id: ln for ln in lines}
    life = dc.lifetimes(ls)
    bubbles, problems = dc.find_bubbles(ls, life)
    feats, errors = [], []
    for b in bubbles:
        f, msg = dc.bubble_feature(b, ls, life, coords, y(2026))
        (feats.append(f) if f else errors.append(msg))
    return feats, problems, errors


def test_bubble_gained():
    # old coast west -> east (land north), new coast bulges south into the sea
    coords = {1: [(0, 0), (1, 0)], 2: [(0, 0), (0.5, -0.3), (1, 0)]}
    feats, problems, errors = bubbles_of([L(1, 1, 2, "1937"), L(2, 1, 2, "2018")], coords)
    assert problems == [] and errors == []
    assert len(feats) == 1
    p = feats[0]["properties"]
    # land since 2018 is in the land of today: the slider paints water before 2018
    assert (p["kind"], p["fill"], p["start_date"], p["end_date"]) == ("gained", "water", "", "2018"), p
    assert (p["new_way_ids"], p["old_way_ids"]) == ("2", "1"), p
    assert p["area_km2"] > 0


def test_bubble_lost():
    # erosion: the new coast is inland
    coords = {1: [(0, 0), (1, 0)], 2: [(0, 0), (0.5, 0.3), (1, 0)]}
    feats, _, _ = bubbles_of([L(1, 1, 2), L(2, 1, 2, "2018")], coords)
    p = feats[0]["properties"]
    # water since 2018: the slider paints land before 2018
    assert (p["kind"], p["fill"], p["start_date"], p["end_date"]) == ("lost", "land", "", "2018"), p


def test_bubble_inside_a_longer_range():
    # 1956- coast with a change 2008-2017 between the same nodes (w202021570 / w202021571)
    out = {1: [(0, 0), (1, 0)], 2: [(0, 0), (0.5, -0.3), (1, 0)]}
    feats, problems, errors = bubbles_of([L(1, 1, 2, "1956"), L(2, 1, 2, "2008", "2017")], out)
    assert problems == [] and errors == []
    p = feats[0]["properties"]
    assert (p["kind"], p["fill"], p["start_date"], p["end_date"]) == ("gained", "land", "2008", "2017"), p
    inland = {1: [(0, 0), (1, 0)], 2: [(0, 0), (0.5, 0.3), (1, 0)]}
    feats, _, _ = bubbles_of([L(1, 1, 2, "1956"), L(2, 1, 2, "2008", "2017")], inland)
    p = feats[0]["properties"]
    assert (p["kind"], p["fill"], p["start_date"], p["end_date"]) == ("lost", "water", "2008", "2017"), p


def test_bubbles_in_stages():
    # 2004 D -> C -> A; 2022 fills C -> B -> A; 2025 fills D -> B (land on the west side)
    x, D, C, B, A, yy = (0, 0), (0.002, 0), (0.002, 0.002), (0.004, 0.003), (0.002, 0.004), (0, 0.004)
    coords = {
        1: [x, D], 2: [D, C], 3: [C, (0.0015, 0.003), A], 4: [C, B], 5: [B, A],
        6: [D, (0.004, 0.001), B], 7: [A, yy],
    }
    lines = [L(1, 9, 10), L(2, 10, 11, "2004"), L(3, 11, 13, "2004"), L(4, 11, 12, "2022"),
             L(5, 12, 13, "2022"), L(6, 10, 12, "2025"), L(7, 13, 14)]
    feats, problems, errors = bubbles_of(lines, coords)
    assert problems == [] and errors == [], (problems, errors)
    got = sorted((f["properties"]["end_date"], f["properties"]["fill"], f["properties"]["kind"],
                  f["properties"]["new_way_ids"], f["properties"]["old_way_ids"]) for f in feats)
    # both fills are land today (the 2022 land stays after 2025): water before each date
    assert got == [("2022", "water", "gained", "4,5", "3"), ("2025", "water", "gained", "6", "2,4")], got


def test_no_bubble_for_a_new_coast():
    # a dated island with nothing before it: no bubble, no problem
    coords = {1: [(0, 0), (1, 0), (1, 1), (0, 0)]}
    feats, problems, _ = bubbles_of([L(1, 1, 1, "1900")], coords)
    assert feats == [] and problems == []


def rings_of(lines, coords):
    ls = {ln.id: ln for ln in lines}
    life = dc.lifetimes(ls)
    out = [dc.ring_feature(w, s, e, coords, y(2026)) for w, s, e in dc.dated_rings(ls, life, y(2026))]
    return [(f["properties"]["kind"], f["properties"]["fill"], f["properties"]["start_date"], f["properties"]["end_date"])
            for f in out if f]


def test_dated_islands():
    ccw = [(0, 0), (1, 0), (1, 1), (0, 1), (0, 0)]
    cw = ccw[::-1]
    # an island that is gone: land only in its years
    assert rings_of([L(1, 1, 1, "1900", "1950")], {1: ccw}) == [("island", "land", "1900", "1950")]
    # a new island (land of today): water before it
    assert rings_of([L(1, 1, 1, "1980")], {1: ccw}) == [("island", "water", "", "1980")]
    # a lake that was filled: water only in its years
    assert rings_of([L(1, 1, 1, "1900", "1950")], {1: cw}) == [("lake", "water", "1900", "1950")]
    # no dates: nothing to paint
    assert rings_of([L(1, 1, 1)], {1: ccw}) == []


def test_bubble_open():
    # the new coast leaves the old one but ends somewhere else
    coords = {1: [(0, 0), (1, 0)], 2: [(0, 0), (1, -1)]}
    feats, problems, _ = bubbles_of([L(1, 1, 2, "1937", "2018"), L(2, 1, 3, "2018")], coords)
    # reported at the end of the new coast, where it should join the old one
    assert feats == [] and [p[:2] for p in problems] == [(2, 3)], problems


def test_new_coast_from_nowhere():
    # a dated coast that touches no other way at its start; the next way of its chain is fine
    ls = [L(1, 1, 2), L(2, 5, 6, "1928"), L(3, 6, 7, "1928")]
    feats, problems, _ = bubbles_of(ls, {1: [(0, 0), (1, 0)], 2: [(0, 1), (1, 1)], 3: [(1, 1), (2, 1)]})
    assert feats == [] and [p[:2] for p in problems] == [(2, 5)], problems


def test_bubble_crossing():
    # the new coast crosses the old one with no node there
    coords = {1: [(0, 0), (1, 0)], 2: [(0, 0), (0.3, -0.2), (0.6, 0.2), (1, 0)]}
    feats, _, errors = bubbles_of([L(1, 1, 2, "1937"), L(2, 1, 2, "2018")], coords)
    assert feats == [] and len(errors) == 1 and "cross" in errors[0], errors


# ---------------------------------------------------------------- loose pieces

def test_loose_pieces():
    km = 1 / 111.32  # about 1 km in degrees at the equator
    lines = {
        # a long open coast (about 100 km) with a 5 km gap in the middle: stays
        1: L(1, 1, 2), 2: L(2, 3, 4),
        # a river bank of 20 km (its ends are too far apart to close), far away: left out
        3: L(3, 5, 6),
        # a small closed island (one way): stays
        4: L(4, 7, 7),
    }
    loc = {1: (0, 0), 2: (50 * km, 0), 3: (55 * km, 0), 4: (100 * km, 0),
           5: (0, 5), 6: (20 * km, 5), 7: (3, 3)}
    assert dc.loose_ids(lines, [1, 2, 3, 4], loc, min_km=50) == {3}
    # without the gap link the two halves (50 km and 45 km) are short too
    assert dc.loose_ids(lines, [1, 2, 3, 4], loc, min_km=50, gap_m=1000) == {1, 2, 3}
    assert dc.loose_ids(lines, [1, 2, 3, 4], loc, min_km=0) == set()
    # a small island with a 100 m gap: osmcoastline can close it, it stays
    lines2 = {5: L(5, 10, 11), 6: L(6, 12, 13)}
    loc2 = {10: (0, 0), 11: (2 * km, 2 * km), 12: (2 * km + 0.0009, 2 * km), 13: (0.0009, 0)}
    assert dc.loose_ids(lines2, [5, 6], loc2, min_km=50) == set()


# ---------------------------------------------------------------- files and osmcoastline

def island(o, x, variant):
    """Counterclockwise square island; with variant=True its east side has an old and a new coast."""
    n0, n1, n2, n3 = o.node(x, 0), o.node(x + 0.01, 0), o.node(x + 0.01, 0.01), o.node(x, 0.01)
    o.way(100, [n0, n1])
    if variant:
        o.way(101, [n1, n2], start_date="1937")
        o.way(102, [n1, o.node(x + 0.015, 0.005), n2], start_date="2018")
    else:
        o.way(101, [n1, n2])
    o.way(103, [n2, n3, n0])


def osmcoastline(pbf, db):
    rc = subprocess.run(["osmcoastline", pbf, f"--output-database={db}", "--output-polygons=land",
                         "--overwrite"], capture_output=True).returncode
    with sqlite3.connect(db) as c:
        land = c.execute("SELECT COUNT(*) FROM land_polygons").fetchone()[0]
        errors = c.execute("SELECT COUNT(*) FROM error_points").fetchone()[0]
    return rc, land, errors


def test_osmcoastline_end_to_end():
    with tempfile.TemporaryDirectory() as tmp:
        o = Osm()
        island(o, 0, variant=True)
        coast = f"{tmp}/coast.osm"
        o.write(coast, with_rels=False)
        subprocess.run(["osmium", "cat", coast, "-o", f"{tmp}/coast.osm.pbf", "--overwrite"], check=True)

        # both coasts in the input: osmcoastline sees a fork and reports errors
        rc_all, _, err_all = osmcoastline(f"{tmp}/coast.osm.pbf", f"{tmp}/all.db")
        assert rc_all >= 1 or err_all > 0, (rc_all, err_all)

        # only the coast of today: one clean island
        subprocess.run([sys.executable, SCRIPT, "current", f"{tmp}/coast.osm.pbf", f"{tmp}/ids.txt", "2026"], check=True)
        with open(f"{tmp}/ids.txt") as f:
            assert f.read().split() == ["w100", "w102", "w103"]
        subprocess.run(["osmium", "getid", "-r", f"{tmp}/coast.osm.pbf", "-i", f"{tmp}/ids.txt",
                        "-o", f"{tmp}/current.osm.pbf", "--overwrite"], check=True)
        rc, land, errors = osmcoastline(f"{tmp}/current.osm.pbf", f"{tmp}/current.db")
        assert (rc, land, errors) == (0, 1, 0), (rc, land, errors)


def test_bubbles_file():
    with tempfile.TemporaryDirectory() as tmp:
        o = Osm()
        island(o, 0, variant=True)
        o.write(f"{tmp}/coast.osm", with_rels=False)
        subprocess.run([sys.executable, SCRIPT, "bubbles", f"{tmp}/coast.osm", f"{tmp}/b.geojsonseq",
                        f"{tmp}/i.geojsonseq", "2026"], check=True)
        with open(f"{tmp}/b.geojsonseq") as f:
            feats = [json.loads(x) for x in f]
        with open(f"{tmp}/i.geojsonseq") as f:
            assert f.read() == ""
        assert len(feats) == 1 and feats[0]["geometry"]["type"] == "Polygon", feats
        p = feats[0]["properties"]
        assert (p["kind"], p["fill"], p["end_date"], p["new_way_ids"], p["old_way_ids"]) == ("gained", "water", "2018", "102", "101"), p
        # the new east side bulges 0.005 deg out of a 0.01 deg side: a triangle of about 0.3 km2
        assert 0.25 < p["area_km2"] < 0.35, p


def test_bubble_ends_in_the_middle_of_a_way():
    with tempfile.TemporaryDirectory() as tmp:
        o = Osm()
        a, m, b = o.node(0, 0), o.node(0.01, 0), o.node(0.02, 0)
        o.way(1, [a, m, b], end_date="1928")
        # the new coast leaves a and stops on m, in the middle of way 1
        o.way(2, [a, o.node(0.005, -0.005), m], start_date="1928")
        o.write(f"{tmp}/coast.osm", with_rels=False)
        subprocess.run([sys.executable, SCRIPT, "bubbles", f"{tmp}/coast.osm", f"{tmp}/b.geojsonseq",
                        f"{tmp}/i.geojsonseq", "2026"], check=True)
        with open(f"{tmp}/i.geojsonseq") as f:
            issues = [json.loads(x)["properties"] for x in f]
        assert len(issues) == 1, issues
        p = issues[0]
        assert p["type"] == "bubble_open" and p["way_ids"] == "1,2" and p["node_ids"] == str(m), p
        assert "split w1" in p["message"], p


def test_check_file():
    with tempfile.TemporaryDirectory() as tmp:
        o = Osm()
        s = o.node(5, 0)
        o.way(1, [s, o.node(5.01, 0)], start_date="1900", end_date="1960")
        o.way(2, [s, o.node(5.01, 0.01)], start_date="1950")
        island(o, 0, variant=True)  # fine: no issue
        o.write(f"{tmp}/coast.osm", with_rels=False)
        subprocess.run([sys.executable, SCRIPT, "check", f"{tmp}/coast.osm", f"{tmp}/issues.geojsonseq"], check=True)
        with open(f"{tmp}/issues.geojsonseq") as f:
            feats = [json.loads(x) for x in f]
        assert len(feats) == 1, feats
        p = feats[0]["properties"]
        assert p["type"] == "variant_open" and p["way_ids"] == "1,2" and p["node_ids"] == str(s), p
        assert "in 1950" in p["message"], p
        assert feats[0]["geometry"]["coordinates"] == [5.0, 0.0]
        keys = {"issue_id", "type", "priority", "way_ids", "way_count", "node_ids",
                "distance_m", "area_km2", "has_dates", "message"}
        assert set(p) == keys and all(v is not None for v in p.values()), p


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print(f"ok {t.__name__}")
    print(f"ok, {len(tests)} tests")

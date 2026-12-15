"""Tests for scripts/coastline_features.py. Plain asserts, no pytest needed.

Run in the image:
  docker run --rm -v $PWD:/src -w /src ohm-coastline python3 tests/test_coastline_features.py
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import coastline_features as cf  # noqa: E402

M = 1 / 111_320  # about 1 m in degrees at the equator


class Osm:
    def __init__(self):
        self.nodes, self.ways, self.rels = {}, [], []
        self._nid = 1000

    def node(self, lon, lat):
        self._nid += 1
        self.nodes[self._nid] = (lon, lat)
        return self._nid

    def way(self, wid, nodes, **tags):
        tags.setdefault("natural", "coastline")
        self.ways.append((wid, nodes, tags))

    def rel(self, rid, way_ids, **tags):
        self.rels.append((rid, way_ids, tags))

    def write(self, path, with_ways=True, with_rels=True):
        out = ['<?xml version="1.0" encoding="UTF-8"?>', '<osm version="0.6">']
        if with_ways:
            for nid, (lon, lat) in sorted(self.nodes.items()):
                out.append(f'<node id="{nid}" version="1" lat="{lat:.7f}" lon="{lon:.7f}"/>')
            for wid, nodes, tags in self.ways:
                out.append(f'<way id="{wid}" version="3">')
                out += [f'<nd ref="{n}"/>' for n in nodes]
                out += [f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()]
                out.append("</way>")
        if with_rels:
            for rid, way_ids, tags in self.rels:
                out.append(f'<relation id="{rid}" version="1">')
                out += [f'<member type="way" ref="{w}" role="outer"/>' for w in way_ids]
                out += [f'<tag k="{k}" v="{v}"/>' for k, v in tags.items()]
                out.append("</relation>")
        out.append("</osm>")
        with open(path, "w") as f:
            f.write("\n".join(out))


def square(osm, lon, lat, size, clockwise):
    pts = [(lon, lat), (lon + size, lat), (lon + size, lat + size), (lon, lat + size)]
    if clockwise:
        pts.reverse()
    ids = [osm.node(*p) for p in pts]
    return ids + [ids[0]]


def build_fixture(tmp):
    o = Osm()
    # A (lon 0): ways 1 -> 2 joined, then a 5 m gap to way 3
    a = [o.node(0, 0), o.node(0.001, 0), o.node(0.002, 0), o.node(0.003, 0), o.node(0.004, 0)]
    o.way(1, a[0:3])
    o.way(2, a[2:5])
    b = [o.node(0.004 + 5 * M, 0), o.node(0.005, 0)]
    o.way(3, b)
    o.rel(900, [1, 2], boundary="administrative", admin_level="2")
    o.rel(901, [1], boundary="administrative", admin_level="4")
    o.rel(902, [3], boundary="protected_area")
    # B (lon 1): ways 10 and 11 both end at the same node
    shared = o.node(1.001, 0)
    o.way(10, [o.node(1.0, 0), shared])
    o.way(11, [o.node(1.002, 0), shared])
    # B2 (lon 1.5): two eras leave the same node, not an error
    era = o.node(1.5, 0)
    o.way(12, [era, o.node(1.501, 0)], start_date="1900", end_date="1950")
    o.way(13, [era, o.node(1.501, 0.001)], start_date="1950")
    # C (lon 2): ccw island ok, small cw ring, big cw lake, cw ring from two ways
    o.way(20, square(o, 2.0, 0, 0.001, clockwise=False))
    o.way(21, square(o, 2.1, 0, 0.001, clockwise=True))   # about 0.01 km2
    o.way(22, square(o, 2.2, 0, 0.05, clockwise=True))    # about 30 km2
    c = square(o, 2.4, 0, 0.001, clockwise=True)
    o.way(70, c[0:3])
    o.way(71, c[2:5])
    # D (lon 3): two undated ways on the same nodes
    d = [o.node(3.0, 0), o.node(3.001, 0), o.node(3.002, 0), o.node(3.003, 0)]
    o.way(30, d)
    o.way(31, d)
    # E (lon 4): same nodes, dates do not cross (Vancouver style)
    e = [o.node(4.0, 0), o.node(4.001, 0), o.node(4.002, 0)]
    o.way(40, e, start_date="1923", end_date="1959")
    o.way(41, e, start_date="1959", end_date="2007")
    # F (lon 5): line that crosses itself
    f = [o.node(5.0, 0), o.node(5.002, 0.002), o.node(5.002, 0), o.node(5.0, 0.002)]
    o.way(50, f)
    # G (lon 6): tiny way
    o.way(60, [o.node(6.0, 0), o.node(6.0 + 0.2 * M, 0)])
    # H (lon 7): one open way far from everything
    o.way(80, [o.node(7.0, 0), o.node(7.0, 0.05), o.node(7.1, 0)])  # ends 11 km apart

    coast, bounds = f"{tmp}/coast.osm", f"{tmp}/bounds.osm"
    o.write(coast, with_rels=False)
    o.write(bounds, with_ways=False)

    errors = f"{tmp}/errors.geojsonseq"
    feats = [
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [3.001, 0]},
         "properties": {"osm_id": 30, "error": "overlap", "geom_type": "point"}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [4.001, 0]},
         "properties": {"osm_id": 40, "error": "overlap", "geom_type": "point"}},
        {"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[0.004, 0], [0.004 + 5 * M, 0]]},
         "properties": {"osm_id": 0, "error": "added_line", "geom_type": "line"}},
        {"type": "Feature", "geometry": {"type": "Point", "coordinates": [9, 9]},
         "properties": {"osm_id": 0, "error": "direction", "geom_type": "point"}},
    ]
    with open(errors, "w") as fh:
        fh.write("\n".join(json.dumps(x) for x in feats) + "\n")
    return coast, bounds, errors


def read_seq(path):
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


def issues_of(issues, type_):
    return [i["properties"] for i in issues if i["properties"]["type"] == type_]


def has_ways(props, *ids):
    return set(props["way_ids"].split(",")) == {str(i) for i in ids}


def run(tmp):
    coast, bounds, errors = build_fixture(tmp)
    # the fixture pieces are short: keep the normal priorities
    old, cf.MAIN_CHAIN_KM = cf.MAIN_CHAIN_KM, 0
    try:
        cf.main(coast, bounds, errors, tmp)
    finally:
        cf.MAIN_CHAIN_KM = old
    return read_seq(f"{tmp}/coastlines.geojsonseq"), read_seq(f"{tmp}/issues.geojsonseq")


def test_all():
    with tempfile.TemporaryDirectory() as tmp:
        lines, issues = run(tmp)
        by_id = {f["properties"]["way_id"]: f["properties"] for f in lines}

        # coastlines layer
        w1, w2, w3 = by_id[1], by_id[2], by_id[3]
        assert w1["dangling_start"] and not w1["dangling_end"], w1
        assert not w2["dangling_start"] and w2["dangling_end"], w2
        assert w1["rel_ids"] == "900,901" and w1["admin_levels"] == "2,4" and w1["rel_count"] == 2, w1
        assert w2["rel_ids"] == "900" and w2["admin_levels"] == "2", w2
        assert w3["rel_ids"] == "" and w3["admin_levels"] == "" and w3["rel_count"] == 0, w3
        assert by_id[20]["closed"] and not by_id[20]["dangling_start"], by_id[20]
        for props in by_id.values():
            assert all(v is not None for v in props.values()), props

        # gap 5 m between way 2 end and way 3 start
        gaps = [g for g in issues_of(issues, "gap") if has_ways(g, 2, 3)]
        assert len(gaps) == 1 and gaps[0]["priority"] == 1 and 4 < gaps[0]["distance_m"] < 6, gaps
        assert "reversed" not in gaps[0]["message"], gaps

        # reversed neighbours
        rev = issues_of(issues, "reversed_neighbour")
        assert any(has_ways(r, 10, 11) and r["priority"] == 1 for r in rev), rev
        assert not any(has_ways(r, 12, 13) for r in rev), "eras that do not cross are fine"
        assert not any(has_ways(r, 30, 31) or has_ways(r, 40, 41) for r in rev), "duplicates are not reversed"

        # rings
        rings = {r["way_ids"]: r for r in issues_of(issues, "clockwise_ring")}
        assert "20" not in rings, "ccw island is fine"
        assert rings["21"]["priority"] == 2 and rings["21"]["area_km2"] < 1, rings["21"]
        assert rings["22"]["priority"] == 3 and rings["22"]["area_km2"] > 1, rings["22"]
        assert rings["70,71"]["issue_id"] == "clockwise_ring:70", rings["70,71"]

        # duplicates, from shared nodes and from osmcoastline
        dups = [d for d in issues_of(issues, "duplicate") if has_ways(d, 30, 31)]
        assert dups and all(d["priority"] == 1 and not d["has_dates"] for d in dups), dups
        dated = [d for d in issues_of(issues, "overlap_dated") if has_ways(d, 40, 41)]
        assert len(dated) == 2 and all(d["priority"] == 4 and d["has_dates"] for d in dated), dated
        assert not any(has_ways(d, 40, 41) for d in issues_of(issues, "duplicate"))

        # shapes
        assert any(has_ways(s, 50) for s in issues_of(issues, "self_intersection"))
        assert any(has_ways(t, 60) for t in issues_of(issues, "tiny_way"))

        # open way far from everything
        assert any(has_ways(d, 80) for d in issues_of(issues, "dangling_end"))

        # pipeline errors
        fixes = issues_of(issues, "pipeline_fix")
        assert len(fixes) == 1 and has_ways(fixes[0], 2, 3), fixes
        with open(f"{tmp}/issues-summary.json") as f:
            summary = json.load(f)
        assert summary["pipeline_errors_not_classified"] == {"direction": 1}, summary

        # every issue has full, non null attributes
        keys = {"issue_id", "type", "priority", "way_ids", "way_count", "node_ids",
                "distance_m", "area_km2", "has_dates", "message"}
        for i in issues:
            assert set(i["properties"]) == keys, i
            assert all(v is not None for v in i["properties"].values()), i

        # issue ids are stable between runs
        ids1 = sorted(i["properties"]["issue_id"] for i in issues)
        _, issues2 = run(tmp)
        assert ids1 == sorted(i["properties"]["issue_id"] for i in issues2)
        assert len(ids1) == len(set(ids1)), "issue ids are unique"


def test_dates():
    assert cf.parse_date("1923") == (1923, 1, 1)
    assert cf.parse_date("-0500-03") == (-500, 3, 1)
    assert cf.parse_date("about 1900") is None

    class W:
        def __init__(self, s, e):
            self.start_date, self.end_date = s, e

    assert not cf.dates_cross(W("1923", "1959"), W("1959", "2007"))
    assert cf.dates_cross(W("1923", "1960"), W("1959", "2007"))
    assert cf.dates_cross(W("", ""), W("1959", "2007"))


def test_bad_dates():
    assert cf.parse_date("1950-13") is None
    assert cf.parse_date("1950-02-32") is None
    assert cf.clean_dates("1950s", "2000") == ("", "2000", "start_date=1950s is not a date (YYYY, YYYY-MM or YYYY-MM-DD)")
    assert cf.clean_dates("2020", "1990") == ("", "", "start_date=2020 is not before end_date=1990")
    assert cf.clean_dates("1900", "1950") == ("1900", "1950", "")
    ways = {
        1: cf.Way(1, 1, [1, 2], [0, 1], [0, 0], "about 1900", ""),
        2: cf.Way(2, 1, [3, 4], [2, 3], [0, 0], "1900", "1950"),
    }
    assert not ways[1].start_date and ways[1].raw_start == "about 1900"
    issues = cf.Issues()
    cf.check_dates(ways, issues)
    assert len(issues.items) == 1
    p = issues.items[0]["properties"]
    assert p["type"] == "bad_date" and p["way_ids"] == "1" and "about 1900" in p["message"], p


def test_loose_pieces():
    ways = {
        # a long coast (about 111 km) with a 20 m gap
        1: cf.Way(1, 1, [1, 2], [0, 1], [0, 0], "", ""),
        2: cf.Way(2, 1, [3, 4], [1 + 20 * M, 2], [0, 0], "", ""),
        # a short loose piece (a river bank) with a 5 m gap, far from the rest
        3: cf.Way(3, 1, [5, 6], [0, 100 * M], [5, 5], "", ""),
        4: cf.Way(4, 1, [7, 8], [105 * M, 300 * M], [5, 5], "", ""),
    }
    starts, ends = cf.endpoint_index(ways)
    issues = cf.Issues()
    cf.check_gaps(ways, starts, ends, cf.open_ends(ways, starts, ends), issues)
    props = [f["properties"] for f in issues.items]
    by_nodes = {(p["type"], p["node_ids"]): p for p in props}
    main_gap = by_nodes[("gap", "2,3")]
    assert main_gap["priority"] == 2 and "loose" not in main_gap["message"], props
    river_gap = by_nodes[("gap", "6,7")]
    assert river_gap["priority"] == 4 and "loose piece of 0.3 km" in river_gap["message"], props
    assert by_nodes[("dangling_end", "1")]["priority"] == 3, props
    # the two far ends of the river piece pair with each other (300 m), also priority 4
    assert by_nodes[("gap", "5,8")]["priority"] == 4, props


def test_pipeline_fix_on_loose_piece():
    ways = {
        # a long coast (about 111 km) and a short loose piece (0.3 km), both closed by osmcoastline
        1: cf.Way(1, 1, [1, 2], [0, 1], [0, 0], "", ""),
        3: cf.Way(3, 1, [5, 6], [0, 300 * M], [5, 5], "", ""),
    }
    starts, ends = cf.endpoint_index(ways)
    issues = cf.Issues()
    _, piece_km = cf.check_gaps(ways, starts, ends, cf.open_ends(ways, starts, ends), issues)
    errors = [
        {"type": "Feature", "properties": {"error": "fixed_end_point", "osm_id": 1},
         "geometry": {"type": "Point", "coordinates": [0, 0]}},
        {"type": "Feature", "properties": {"error": "fixed_end_point", "osm_id": 3},
         "geometry": {"type": "Point", "coordinates": [0, 5]}},
    ]
    cf.check_pipeline_errors(ways, errors, issues, piece_km)
    fixes = {p["way_ids"]: p["priority"] for p in (f["properties"] for f in issues.items) if p["type"] == "pipeline_fix"}
    assert fixes == {"1": 2, "3": 4}, fixes


if __name__ == "__main__":
    test_loose_pieces()
    test_pipeline_fix_on_loose_piece()
    test_dates()
    test_bad_dates()
    test_all()
    print("ok")

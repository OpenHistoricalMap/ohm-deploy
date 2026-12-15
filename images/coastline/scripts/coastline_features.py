"""Build the coastline and issue layers for coastline-ohm.pmtiles.

Usage: python3 -I coastline_features.py COASTLINE_PBF BOUNDARIES_PBF PIPELINE_ERRORS OUT_DIR

  COASTLINE_PBF    natural=coastline ways (osmium tags-filter output)
  BOUNDARIES_PBF   boundary=administrative relations without members (-R)
  PIPELINE_ERRORS  osmcoastline errors as GeoJSONSeq (EPSG:4326), with geom_type
  OUT_DIR          gets coastlines.geojsonseq, issues.geojsonseq, issues-summary.json

All feature attributes are strings, numbers or booleans, never null.
Dates are only used to classify overlaps, never to filter ways.
"""
import json
import math
import os
import re
import sys
import time
from array import array
from collections import Counter, defaultdict

import numpy as np
import osmium
import shapely
from shapely.geometry import LineString, Point, Polygon, mapping, shape

GAP_MAX_M = 10_000
# gaps and open ends on a piece shorter than this (ways joined by nodes and gaps) get
# priority 4: rivers and loose pieces, not the coast of a continent or a big island
MAIN_CHAIN_KM = float(os.environ.get("MAIN_CHAIN_KM", "50"))
DUPLICATE_RATIO = 0.8
TINY_WAY_M = 1.0
MAX_IDS = 100  # ids kept in way_ids, way_count has the real number
EARTH_R = 6_371_008.8


def log(msg):
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} [coastline_features.py] {msg}",
          file=sys.stderr, flush=True)


# ---------------------------------------------------------------- geometry

def haversine_m(lon1, lat1, lon2, lat2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_R * math.asin(min(1.0, math.sqrt(a)))


def line_length_m(lons, lats):
    return sum(haversine_m(lons[i], lats[i], lons[i + 1], lats[i + 1]) for i in range(len(lons) - 1))


def ring_area_km2(lons, lats):
    """Spherical area of a closed ring, always positive."""
    total = 0.0
    for i in range(len(lons) - 1):
        l1, l2 = math.radians(lons[i]), math.radians(lons[i + 1])
        total += (l2 - l1) * (2 + math.sin(math.radians(lats[i])) + math.sin(math.radians(lats[i + 1])))
    return abs(total) * EARTH_R ** 2 / 2 / 1e6


def crosses_antimeridian(lons):
    return any(abs(lon) >= 179.999 for lon in lons) or (max(lons) - min(lons) > 180)


# ---------------------------------------------------------------- dates

DATE_RE = re.compile(r"^(-?\d{1,4})(?:-(\d{2}))?(?:-(\d{2}))?$")


def parse_date(value):
    """OHM date (YYYY, YYYY-MM, YYYY-MM-DD, negative years ok) as a sortable tuple, or None."""
    m = DATE_RE.match((value or "").strip())
    if not m:
        return None
    month, day = int(m.group(2) or 1), int(m.group(3) or 1)
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return None
    return (int(m.group(1)), month, day)


def clean_dates(start, end):
    """(start, end, problem). A wrong date is dropped, as if the tag was not there, and
    `problem` says why, so the mapper can fix it. start >= end drops both."""
    start, end = (start or "").strip(), (end or "").strip()
    problems = []
    for key, value in (("start_date", start), ("end_date", end)):
        if value and parse_date(value) is None:
            problems.append(f"{key}={value} is not a date (YYYY, YYYY-MM or YYYY-MM-DD)")
    if start and parse_date(start) is None:
        start = ""
    if end and parse_date(end) is None:
        end = ""
    if start and end and parse_date(start) >= parse_date(end):
        problems.append(f"start_date={start} is not before end_date={end}")
        start = end = ""
    return start, end, "; ".join(problems)


def date_range(way):
    start = parse_date(way.start_date)
    end = parse_date(way.end_date)
    return (start or (-10 ** 9, 1, 1), end or (10 ** 9, 1, 1))


def dated(way):
    return bool(way.start_date or way.end_date)


def dates_cross(a, b):
    """True when the two ways exist at the same time. end_date is exclusive."""
    (s1, e1), (s2, e2) = date_range(a), date_range(b)
    return s1 < e2 and s2 < e1


# ---------------------------------------------------------------- data

class Way:
    __slots__ = ("id", "version", "nodes", "lons", "lats", "start_date", "end_date",
                 "raw_start", "raw_end", "date_problem")

    def __init__(self, wid, version, nodes, lons, lats, start_date, end_date):
        self.id, self.version = wid, version
        self.nodes, self.lons, self.lats = nodes, lons, lats
        # the tags as mapped, for the coastlines layer; the clean dates for the checks
        self.raw_start, self.raw_end = start_date, end_date
        self.start_date, self.end_date, self.date_problem = clean_dates(start_date, end_date)

    @property
    def first(self):
        return self.nodes[0]

    @property
    def last(self):
        return self.nodes[-1]

    @property
    def closed(self):
        return len(self.nodes) > 3 and self.first == self.last

    def coords(self):
        return list(zip(self.lons, self.lats))


def read_relations(path):
    """way id -> list of (relation id, admin_level string)."""
    way_rels = defaultdict(list)
    for obj in osmium.FileProcessor(path, osmium.osm.RELATION):
        if obj.tags.get("boundary") != "administrative":
            continue
        level = obj.tags.get("admin_level", "") or ""
        for m in obj.members:
            if m.type == "w":
                way_rels[m.ref].append((obj.id, level))
    return way_rels


def read_ways(path):
    ways, skipped = {}, 0
    fp = osmium.FileProcessor(path, osmium.osm.NODE | osmium.osm.WAY).with_locations()
    for obj in fp:
        if not obj.is_way():
            continue
        nodes, lons, lats = array("q"), array("d"), array("d")
        ok = True
        for n in obj.nodes:
            if not n.location.valid():
                ok = False
                break
            nodes.append(n.ref)
            lons.append(n.location.lon)
            lats.append(n.location.lat)
        if not ok:
            skipped += 1
            continue
        ways[obj.id] = Way(obj.id, obj.version, nodes, lons, lats,
                           obj.tags.get("start_date", "") or "", obj.tags.get("end_date", "") or "")
    if skipped:
        log(f"skipped {skipped} ways with missing nodes")
    return ways


# ---------------------------------------------------------------- issues

class Issues:
    def __init__(self):
        self.items = []

    def add(self, type_, priority, geom, ways, nodes=(), distance_m=0.0, area_km2=0.0,
            message="", has_dates=None, id_key=None):
        way_ids = sorted(w.id for w in ways)
        key = id_key if id_key is not None else ",".join(str(i) for i in way_ids)
        if nodes:
            key += ":" + ",".join(str(n) for n in nodes)
        self.items.append({
            "type": "Feature",
            "geometry": mapping(geom),
            "properties": {
                "issue_id": f"{type_}:{key}",
                "type": type_,
                "priority": int(priority),
                "way_ids": ",".join(str(i) for i in way_ids[:MAX_IDS]),
                "way_count": len(way_ids),
                "node_ids": ",".join(str(n) for n in nodes),
                "distance_m": round(float(distance_m), 2),
                "area_km2": round(float(area_km2), 4),
                "has_dates": bool(has_dates if has_dates is not None else any(dated(w) for w in ways)),
                "message": message or "",
            },
        })


def endpoint_index(ways):
    starts, ends = defaultdict(list), defaultdict(list)
    for w in ways.values():
        starts[w.first].append(w.id)
        ends[w.last].append(w.id)
    return starts, ends


def check_reversed(ways, starts, ends, dup_pairs, issues):
    """Ways that start (or end) at the same node. Duplicates are skipped, they have their own issue."""
    for index, label in ((starts, "start"), (ends, "end")):
        for node, ids in index.items():
            ids = sorted(set(ids))
            if len(ids) < 2:
                continue
            if all((a, b) in dup_pairs for k, a in enumerate(ids) for b in ids[k + 1:]):
                continue
            ws = [ways[i] for i in ids]
            pairs = [(a, b) for k, a in enumerate(ws) for b in ws[k + 1:]]
            # Versions of different eras often leave the same node, that is fine
            if all(dated(a) and dated(b) and not dates_cross(a, b) for a, b in pairs):
                continue
            prio = 1 if not any(dated(w) for w in ws) else 2
            w = ws[0]
            i = 0 if label == "start" else -1
            issues.add("reversed_neighbour", prio, Point(w.lons[i], w.lats[i]), ws, nodes=(node,),
                       message=f"{len(ids)} ways {label} at the same node, one must be reversed")


def open_ends(ways, starts, ends):
    """Ends that touch no other coastline end. (way, node, lon, lat, 'start'|'end')."""
    out = []
    for w in ways.values():
        if w.closed:
            continue
        if set(starts[w.first]) | set(ends[w.first]) == {w.id} and w.id not in ends[w.first]:
            out.append((w, w.first, w.lons[0], w.lats[0], "start"))
        if set(starts[w.last]) | set(ends[w.last]) == {w.id} and w.id not in starts[w.last]:
            out.append((w, w.last, w.lons[-1], w.lats[-1], "end"))
    return out


def gap_class(d):
    if d < 10:
        return "<10m", 1
    if d < 1000:
        return "10m-1km", 2
    return "1-10km", 3


def piece_lengths_km(ways, starts, ends, links):
    """Length of the piece each way is on: ways joined at their end nodes and by the gap links."""
    parent = {i: i for i in ways}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    for index in (starts, ends):
        for node, ids in index.items():
            touching = set(ids) | set(starts.get(node, ())) | set(ends.get(node, ()))
            first = next(iter(touching))
            for i in touching:
                union(first, i)
    for a, b in links:
        union(a, b)
    total = defaultdict(float)
    for w in ways.values():
        total[find(w.id)] += line_length_m(w.lons, w.lats)
    return {i: total[find(i)] / 1000 for i in ways}


def check_gaps(ways, starts, ends, ends_list, issues):
    """Pair each open end with the nearest other open end within GAP_MAX_M, each end once.
    Gaps and open ends on a short loose piece get priority 4 (see MAIN_CHAIN_KM).
    Returns the number of open ends and the piece length of each way."""
    if not ends_list:
        return 0, {}
    pts = shapely.points([(e[2], e[3]) for e in ends_list])
    tree = shapely.STRtree(pts)
    # degrees for GAP_MAX_M at each latitude (longitude is the wide one)
    dist_deg = np.array([GAP_MAX_M / (111_320 * max(math.cos(math.radians(e[3])), 0.01)) for e in ends_list])
    src, dst = tree.query(pts, predicate="dwithin", distance=dist_deg)
    pairs = []
    for i, j in zip(src, dst):
        if i >= j:
            continue
        a, b = ends_list[i], ends_list[j]
        d = haversine_m(a[2], a[3], b[2], b[3])
        if d <= GAP_MAX_M:
            pairs.append((d, i, j))
    pairs.sort()
    used, chosen = set(), []
    for d, i, j in pairs:
        if i in used or j in used:
            continue
        used.update((i, j))
        chosen.append((d, i, j))
    piece_km = piece_lengths_km(ways, starts, ends,
                                [(ends_list[i][0].id, ends_list[j][0].id) for _, i, j in chosen])

    def loose(w):
        return piece_km[w.id] < MAIN_CHAIN_KM

    def note(w):
        return f" (loose piece of {piece_km[w.id]:.1f} km)" if loose(w) else ""

    for d, i, j in chosen:
        a, b = ends_list[i], ends_list[j]
        label, prio = gap_class(d)
        if loose(a[0]):
            prio = 4
        # end -> start joins as they are, same side means one way must be reversed
        reverse = a[4] == b[4]
        nodes = tuple(sorted((a[1], b[1])))
        msg = f"gap {label}" + (", one way must be reversed to join" if reverse else "") + note(a[0])
        issues.add("gap", prio, LineString([(a[2], a[3]), (b[2], b[3])]), [a[0], b[0]] if a[0] is not b[0] else [a[0]],
                   nodes=nodes, distance_m=d, message=msg)
    for k, (w, node, lon, lat, side) in enumerate(ends_list):
        if k not in used:
            issues.add("dangling_end", 4 if loose(w) else 3, Point(lon, lat), [w], nodes=(node,),
                       message=f"open {side}, no other open end within {GAP_MAX_M // 1000} km" + note(w))
    return len(ends_list), piece_km


def build_chains(ways, starts):
    """Follow end -> start links. Returns closed chains as lists of ways."""
    nxt = {}
    for w in ways.values():
        cands = [i for i in starts.get(w.last, []) if i != w.id]
        if len(cands) == 1:
            nxt[w.id] = cands[0]
    rings, seen = [], set()
    for w in ways.values():
        if w.id in seen:
            continue
        if w.closed:
            seen.add(w.id)
            rings.append([w])
            continue
        chain, cur = [w.id], w.id
        visited = {w.id}
        while cur in nxt and nxt[cur] not in visited:
            cur = nxt[cur]
            chain.append(cur)
            visited.add(cur)
        if cur in nxt and nxt[cur] == w.id and not (visited & seen):
            seen.update(visited)
            rings.append([ways[i] for i in chain])
    return rings


def check_rings(ways, starts, issues):
    for ring in build_chains(ways, starts):
        lons, lats = array("d"), array("d")
        for k, w in enumerate(ring):
            skip = 1 if k else 0
            lons.extend(w.lons[skip:])
            lats.extend(w.lats[skip:])
        if len(lons) < 4 or crosses_antimeridian(lons):
            continue
        lr = shapely.LinearRing(list(zip(lons, lats)))
        if lr.is_ccw:
            continue
        area = ring_area_km2(lons, lats)
        poly = Polygon(lr)
        pt = poly.representative_point() if poly.is_valid else lr.centroid
        issues.add("clockwise_ring", 2 if area < 1 else 3, pt, ring, area_km2=area,
                   id_key=str(min(w.id for w in ring)),
                   message="clockwise ring: ok for a lake or inland sea, reverse it if it is an island")


def self_intersection_point(line):
    """A point where the line crosses itself, or its first point."""
    parts = shapely.unary_union(line)
    if parts.geom_type != "MultiLineString":
        return Point(line.coords[0])
    count = Counter()
    for p in parts.geoms:
        count[p.coords[0]] += 1
        count[p.coords[-1]] += 1
    ends = {line.coords[0], line.coords[-1]}
    for c, n in count.most_common():
        if n >= 3 or (n >= 2 and c not in ends):
            return Point(c)
    return Point(line.coords[0])


def check_way_shapes(ways, issues):
    for w in ways.values():
        n = len(w.nodes)
        length = line_length_m(w.lons, w.lats) if n >= 2 else 0.0
        if n < 2 or length < TINY_WAY_M:
            issues.add("tiny_way", 4, Point(w.lons[0], w.lats[0]), [w], distance_m=length,
                       message=f"way with {n} nodes and {length:.2f} m")
            continue
        line = LineString(w.coords())
        if not line.is_simple:
            issues.add("self_intersection", 2, self_intersection_point(line), [w],
                       message="way crosses itself")


def classify_pair(a, b):
    """duplicate / overlap_dated for two ways on the same place, with priority."""
    if not dated(a) and not dated(b):
        return "duplicate", 1
    if (dated(a) and dated(b)) and not dates_cross(a, b):
        return "overlap_dated", 4
    return "duplicate", 2


def check_duplicates(ways, issues):
    """Ways that share most of their nodes."""
    ids = list(ways)
    if not ids:
        return set()
    node_arr = np.concatenate([np.frombuffer(ways[i].nodes, dtype=np.int64) for i in ids])
    way_arr = np.repeat(np.arange(len(ids), dtype=np.int32),
                        np.fromiter((len(ways[i].nodes) for i in ids), dtype=np.int64, count=len(ids)))
    # sort by node, then way
    order = np.lexsort((way_arr, node_arr))
    node_arr, way_arr = node_arr[order], way_arr[order]
    del order
    # one entry per (node, way): closed ways repeat their first node
    keep = np.ones(len(node_arr), dtype=bool)
    keep[1:] = (node_arr[1:] != node_arr[:-1]) | (way_arr[1:] != way_arr[:-1])
    node_arr, way_arr = node_arr[keep], way_arr[keep]
    # keep only nodes used by 2+ ways, so the groups below are few and small
    same = node_arr[1:] == node_arr[:-1]
    keep = np.zeros(len(node_arr), dtype=bool)
    keep[1:] |= same
    keep[:-1] |= same
    node_arr, way_arr = node_arr[keep], way_arr[keep]
    del keep, same
    shared = Counter()
    bounds = np.flatnonzero(np.diff(node_arr)) + 1
    del node_arr
    for grp in np.split(way_arr, bounds):
        for x in range(len(grp)):
            for y in range(x + 1, len(grp)):
                shared[(int(grp[x]), int(grp[y]))] += 1
    del way_arr, bounds
    found = set()
    for (x, y), n in shared.items():
        a, b = ways[ids[x]], ways[ids[y]]
        small = min(len(set(a.nodes)), len(set(b.nodes)))
        if small < 2 or n / small < DUPLICATE_RATIO:
            continue
        type_, prio = classify_pair(a, b)
        shorter = a if len(a.nodes) <= len(b.nodes) else b
        issues.add(type_, prio, LineString(shorter.coords()), [a, b],
                   message=f"ways share {n} of {small} nodes")
        found.add(tuple(sorted((a.id, b.id))))
    return found


def read_pipeline_errors(path):
    out = []
    with open(path) as f:
        for line in f:
            line = line.strip().lstrip("\x1e")
            if line:
                out.append(json.loads(line))
    return out


def check_pipeline_errors(ways, errors, issues, piece_km):
    """Classify osmcoastline errors. Every overlap / intersection ends in exactly one type.
    A gap closed by osmcoastline on a short loose piece gets priority 4, like check_gaps."""
    line_list = list(ways.values())
    tree = shapely.STRtree([LineString(w.coords()) if len(w.nodes) >= 2 else Point(w.lons[0], w.lats[0])
                            for w in line_list])
    other = Counter()
    for feat in errors:
        props = feat.get("properties") or {}
        err = str(props.get("error") or "")
        geom = shape(feat["geometry"])
        osm_id = int(props.get("osm_id") or 0)
        if err in ("added_line", "fixed_end_point"):
            # ways whose ends touch the fix, about 1 m
            idx = tree.query(geom.boundary if geom.geom_type == "LineString" else geom,
                             predicate="dwithin", distance=1e-5)
            ids = {line_list[i].id for i in idx} | ({osm_id} if osm_id in ways else set())
            near = [ways[i] for i in sorted(ids)]
            loose = bool(near) and all(piece_km.get(w.id, 0) < MAIN_CHAIN_KM for w in near)
            issues.add("pipeline_fix", 4 if loose else 2, geom, near, id_key=f"{err}:{round(geom.centroid.x, 6)},{round(geom.centroid.y, 6)}",
                       message=f"osmcoastline {err}: gap closed by osmcoastline, fix it in the data")
        elif err in ("overlap", "intersection"):
            # ways under the error, about 1 m
            idx = tree.query(geom, predicate="dwithin", distance=1e-5)
            near = sorted({line_list[i].id for i in idx})
            if osm_id in ways and osm_id not in near:
                near.append(osm_id)
            ws = [ways[i] for i in near]
            type_, prio, msg = "overlap", 2, f"osmcoastline {err}"
            if len(ws) >= 2:
                pairs = [(a, b) for k, a in enumerate(ws) for b in ws[k + 1:]]
                if all(dated(a) and dated(b) and not dates_cross(a, b) for a, b in pairs):
                    type_, prio, msg = "overlap_dated", 4, f"osmcoastline {err} between ways of different dates"
                elif len(ws) == 2 and not dated(ws[0]) and not dated(ws[1]):
                    type_, prio, msg = "duplicate", 1, f"osmcoastline {err} between ways without dates"
            issues.add(type_, prio, geom, ws,
                       id_key=f"{err}:{round(geom.centroid.x, 6)},{round(geom.centroid.y, 6)}", message=msg)
        else:
            other[err] += 1
    return other


# ---------------------------------------------------------------- output

def coastline_features(ways, way_rels, starts, ends):
    for w in ways.values():
        rels = way_rels.get(w.id, [])
        if len(w.nodes) < 2:
            continue
        dangling_start = not w.closed and not any(i != w.id for i in ends.get(w.first, []))
        dangling_end = not w.closed and not any(i != w.id for i in starts.get(w.last, []))
        levels = sorted({lvl for _, lvl in rels if lvl}, key=lambda s: (len(s), s))
        yield {
            "type": "Feature",
            "geometry": {"type": "LineString", "coordinates": w.coords()},
            "properties": {
                "way_id": w.id,
                "version": w.version,
                "first_node": w.first,
                "last_node": w.last,
                "closed": w.closed,
                "dangling_start": dangling_start,
                "dangling_end": dangling_end,
                "rel_ids": ",".join(str(r) for r in sorted({r for r, _ in rels})),
                "admin_levels": ",".join(levels),
                "rel_count": len({r for r, _ in rels}),
                "start_date": w.raw_start,
                "end_date": w.raw_end,
            },
        }


def write_seq(path, features):
    n = 0
    with open(path, "w") as f:
        for feat in features:
            f.write(json.dumps(feat, separators=(",", ":")) + "\n")
            n += 1
    return n


def check_dates(ways, issues):
    """Dates that are not dates, or a start that is not before the end. They are ignored
    by the checks and by dated_coastlines.py, so the way acts as if it had no such tag."""
    for w in ways.values():
        if w.date_problem:
            issues.add("bad_date", 2, Point(w.lons[0], w.lats[0]), [w], has_dates=True,
                       message=f"{w.date_problem}: the date is ignored until it is fixed")


def main(coast_pbf, boundaries_pbf, errors_path, out_dir):
    log("reading boundary relations")
    way_rels = read_relations(boundaries_pbf)
    log("reading coastline ways")
    ways = read_ways(coast_pbf)
    log(f"{len(ways)} coastline ways")
    starts, ends = endpoint_index(ways)

    log("writing coastline features")
    n_lines = write_seq(f"{out_dir}/coastlines.geojsonseq", coastline_features(ways, way_rels, starts, ends))

    issues = Issues()
    log("checking duplicates")
    dup_pairs = check_duplicates(ways, issues)
    check_reversed(ways, starts, ends, dup_pairs, issues)
    log("checking gaps")
    n_open, piece_km = check_gaps(ways, starts, ends, open_ends(ways, starts, ends), issues)
    log("checking rings")
    check_rings(ways, starts, issues)
    log("checking way shapes")
    check_way_shapes(ways, issues)
    log("checking dates")
    check_dates(ways, issues)
    log("checking pipeline errors")
    other = check_pipeline_errors(ways, read_pipeline_errors(errors_path), issues, piece_km)
    n_issues = write_seq(f"{out_dir}/issues.geojsonseq", issues.items)

    by_type, by_prio = Counter(), defaultdict(Counter)
    for it in issues.items:
        p = it["properties"]
        by_type[p["type"]] += 1
        by_prio[p["type"]][str(p["priority"])] += 1
    summary = {
        "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "coastline_ways": n_lines,
        "open_ends": n_open,
        "issues": n_issues,
        "by_type": dict(sorted(by_type.items())),
        "by_type_priority": {k: dict(sorted(v.items())) for k, v in sorted(by_prio.items())},
        "pipeline_errors_not_classified": dict(sorted(other.items())),
    }
    with open(f"{out_dir}/issues-summary.json", "w") as f:
        json.dump(summary, f, indent=2)
    log(f"coastlines={n_lines} issues={n_issues} {dict(by_type)}")
    return summary


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit(__doc__)
    main(*sys.argv[1:])

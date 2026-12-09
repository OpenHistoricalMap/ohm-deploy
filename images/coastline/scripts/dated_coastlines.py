"""Dated coastlines: pick the coastline of today for osmcoastline, and check the dates.

osmcoastline does not read start_date / end_date. When an old and a new coast of the same
place are both in its input, the land breaks. This script decides which ways are active,
with the same rules as the coastline editor (coastline-editor/src/osm/validate.ts):

- A way lives from start_date (or always) to end_date (exclusive, or forever).
- A way with no end_date ends when a later way with no end_date leaves its first node or
  reaches its last node: the new coast took its place. This works for one variant (same
  two end nodes) and for a chain (new D->B replaces old D->C and C->B).
- A range inside another one wins for its years (1956- with 2008-2017 is fine).
- In every year, at most one active way may leave a node and at most one may reach it.

Usage:
  python3 -I dated_coastlines.py current COASTLINE_PBF OUT_IDS [TODAY]
      ids of the ways active today (w123 per line), for: osmium getid -r -i OUT_IDS.
      Short open pieces (see MAIN_CHAIN_KM) are left out
  python3 -I dated_coastlines.py check COASTLINE_PBF OUT_GEOJSONSEQ
      date issues (variant_open), same attributes as coastline_features.py issues
  python3 -I dated_coastlines.py bubbles COASTLINE_PBF OUT_BUBBLES OUT_ISSUES [TODAY]
      the land that changed, ready for the OHM time slider. The land of today comes from
      osmcoastline; each polygon here says what to paint on top of it and when:
        fill        land | water
        start_date  paint from this date (empty = since always)
        end_date    paint until this date (empty = until today)
      kind says why: gained / lost (between an old and a new coast), island / lake
      (a dated closed ring). Also the bubble_open / bubble_crossing issues

Only the end nodes and the dates of each way are kept in memory, not the geometry.
"""
import datetime
import json
import math
import os
import sys
import time
from collections import Counter, defaultdict

import osmium

from shapely.geometry import Polygon, mapping

# python3 -I does not put this folder on the path: coastline_features.py is next to us
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coastline_features import GAP_MAX_M, MAX_IDS, clean_dates, haversine_m, parse_date, ring_area_km2  # noqa: E402

# open pieces of coast shorter than this (from end to end, gaps of GAP_MAX_M included) are
# left out of osmcoastline: river banks and loose bits make no land, only errors
MAIN_CHAIN_KM = float(os.environ.get("MAIN_CHAIN_KM", "50"))

def log(msg):
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} [dated_coastlines.py] {msg}",
          file=sys.stderr, flush=True)


MIN = (-10 ** 9, 1, 1)
MAX = (10 ** 9, 1, 1)


class Line:
    """A coastline way: id, end nodes and dates. No geometry."""
    __slots__ = ("id", "first", "last", "start_date", "end_date")

    def __init__(self, wid, first, last, start_date="", end_date=""):
        self.id, self.first, self.last = wid, first, last
        # a wrong date is ignored (coastline_features.py reports it as bad_date)
        self.start_date, self.end_date, _ = clean_dates(start_date, end_date)

    @property
    def dated(self):
        return bool(self.start_date or self.end_date)


def read_lines(path):
    """way id -> Line, for every way of the file (natural=coastline after osmium tags-filter)."""
    lines = {}
    for w in osmium.FileProcessor(path, osmium.osm.WAY):
        if len(w.nodes) < 2:
            continue
        lines[w.id] = Line(w.id, w.nodes[0].ref, w.nodes[-1].ref,
                           w.tags.get("start_date", ""), w.tags.get("end_date", ""))
    return lines


def endpoint_index(lines):
    starts, ends = defaultdict(list), defaultdict(list)
    for ln in lines.values():
        starts[ln.first].append(ln.id)
        ends[ln.last].append(ln.id)
    return starts, ends


def lifetimes(lines, starts=None, ends=None):
    """way id -> (start, end) as date tuples, end exclusive, with the implicit end."""
    if starts is None:
        starts, ends = endpoint_index(lines)
    out = {}
    for ln in lines.values():
        s = parse_date(ln.start_date) or MIN
        e = parse_date(ln.end_date)
        if e is None:
            later = []
            for oid in starts.get(ln.first, []) + ends.get(ln.last, []):
                o = lines[oid]
                if oid == ln.id or o.end_date:
                    continue
                os_ = parse_date(o.start_date)
                if os_ is not None and os_ > s:
                    later.append(os_)
            e = min(later) if later else MAX
        out[ln.id] = (s, e)
    return out


def active_ids(lines, life, today):
    """Ids of the ways that exist on `today` (a date tuple). Undated ways always exist."""
    return sorted(wid for wid, (s, e) in life.items() if s <= today < e)


def _inside(a, b):
    """True when range a is strictly inside range b."""
    return b[0] <= a[0] and a[1] <= b[1] and a != b


def node_conflicts(lines, life, starts=None, ends=None):
    """Nodes where two active ways leave (or reach) the node in the same year.

    Only nodes with at least one dated way are checked; two undated ways at a node are a
    plain topology error that coastline_features.py reports (reversed_neighbour).
    Returns a list of (node, 'start' | 'end', year tuple, [way ids]).
    """
    if starts is None:
        starts, ends = endpoint_index(lines)
    out = []
    for index, label in ((starts, "start"), (ends, "end")):
        for node, ids in index.items():
            ids = sorted(set(ids))
            if len(ids) < 2 or not any(lines[i].dated for i in ids):
                continue
            times = {MIN}
            for i in ids:
                times.update(t for t in life[i] if t not in (MIN, MAX))
            seen = set()
            for t in sorted(times):
                act = [i for i in ids if life[i][0] <= t < life[i][1]]
                act = [i for i in act if not any(o != i and _inside(life[o], life[i]) for o in act)]
                if len(act) < 2:
                    continue
                key = tuple(act)
                if key not in seen:
                    seen.add(key)
                    out.append((node, label, t, act))
    return out


def node_locations(path, wanted):
    """node id -> (lon, lat), only for the wanted nodes (one pass over the nodes)."""
    out = {}
    if not wanted:
        return out
    for n in osmium.FileProcessor(path, osmium.osm.NODE):
        if n.id in wanted:
            out[n.id] = (n.location.lon, n.location.lat)
    return out


def year_text(t):
    return "with no dates" if t == MIN else f"in {t[0]}"


def conflict_issues(lines, conflicts, locations):
    """GeoJSON features, same attributes as the issues of coastline_features.py."""
    feats = []
    for node, label, t, ids in conflicts:
        if node not in locations:
            continue
        ids = sorted(ids)
        feats.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": list(locations[node])},
            "properties": {
                "issue_id": f"variant_open:{','.join(map(str, ids))}:{node}",
                "type": "variant_open",
                "priority": 2,
                "way_ids": ",".join(str(i) for i in ids[:MAX_IDS]),
                "way_count": len(ids),
                "node_ids": str(node),
                "distance_m": 0.0,
                "area_km2": 0.0,
                "has_dates": any(lines[i].dated for i in ids),
                "message": f"{len(ids)} ways {label} at this node {year_text(t)}: "
                           "add end_date to the old one, or reverse one",
            },
        })
    return feats


def loose_ids(lines, ids, locations, min_km=MAIN_CHAIN_KM, gap_m=GAP_MAX_M):
    """Ids of the ways on short open pieces: river banks and loose bits.

    Ways are joined at their end nodes and across gaps up to gap_m (osmcoastline may close
    those). A piece is loose when it has an open end and its end nodes fit in a box whose
    diagonal is shorter than min_km. Closed rings (islands) always stay.
    """
    if min_km <= 0 or not ids:
        return set()
    parent = {i: i for i in ids}

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[ra] = rb

    by_node = defaultdict(list)
    balance = Counter()  # starts - ends at each node: not 0 is an open end
    for i in ids:
        ln = lines[i]
        by_node[ln.first].append(i)
        by_node[ln.last].append(i)
        balance[ln.first] += 1
        balance[ln.last] -= 1
    for ws in by_node.values():
        for w in ws[1:]:
            union(ws[0], w)
    # open ends closer than gap_m: same piece (a grid of about gap_m cells)
    open_nodes = [n for n, b in balance.items() if b != 0 and n in locations]
    paired = set()  # open ends with another open end within gap_m: osmcoastline may close them
    cell = gap_m / 111_320
    grid = defaultdict(list)
    for n in open_nodes:
        lon, lat = locations[n]
        grid[(int(lon // cell), int(lat // cell))].append(n)
    for n in open_nodes:
        lon, lat = locations[n]
        cx, cy = int(lon // cell), int(lat // cell)
        # a cell is narrower than gap_m in longitude away from the equator
        reach = int(math.ceil(1 / max(math.cos(math.radians(lat)), 0.05)))
        for dx in range(-reach, reach + 1):
            for dy in (-1, 0, 1):
                for m in grid.get((cx + dx, cy + dy), ()):
                    if m != n and haversine_m(lon, lat, *locations[m]) <= gap_m:
                        union(by_node[n][0], by_node[m][0])
                        paired.add(n)
    # box and open ends of each piece
    box, is_open = {}, set()
    for n, ws in by_node.items():
        r = find(ws[0])
        if balance[n] != 0 and n not in paired:
            is_open.add(r)
        if n not in locations:
            continue
        lon, lat = locations[n]
        b = box.get(r)
        box[r] = (lon, lat, lon, lat) if b is None else (min(b[0], lon), min(b[1], lat), max(b[2], lon), max(b[3], lat))
    loose_roots = {r for r in is_open if r in box and haversine_m(*box[r]) < min_km * 1000}
    return {i for i in ids if find(i) in loose_roots}


def cmd_current(pbf, out_ids, today=None):
    today = parse_date(today) if today else datetime.date.today().timetuple()[:3]
    lines = read_lines(pbf)
    life = lifetimes(lines)
    ids = active_ids(lines, life, today)
    locations = node_locations(pbf, {n for i in ids for n in (lines[i].first, lines[i].last)})
    loose = loose_ids(lines, ids, locations)
    with open(out_ids, "w") as f:
        f.write("".join(f"w{i}\n" for i in ids if i not in loose))
    log(f"{len(ids)} of {len(lines)} coastline ways are active on {today[0]:04d}-{today[1]:02d}-{today[2]:02d}, "
        f"{len(loose)} left out on loose pieces under {MAIN_CHAIN_KM:g} km")


def cmd_check(pbf, out_path):
    lines = read_lines(pbf)
    starts, ends = endpoint_index(lines)
    life = lifetimes(lines, starts, ends)
    conflicts = node_conflicts(lines, life, starts, ends)
    locations = node_locations(pbf, {c[0] for c in conflicts})
    feats = conflict_issues(lines, conflicts, locations)
    with open(out_path, "w") as f:
        for ft in feats:
            f.write(json.dumps(ft) + "\n")
    log(f"{len(feats)} date issues")


# ---------------------------------------------------------------- bubbles

MAX_PATH = 2000  # ways followed on one side before we give up (a continent is long)


def date_text(t):
    if t in (MIN, MAX):
        return ""
    return f"{t[0]:04d}" if t[0] >= 0 else f"-{-t[0]:04d}"


class Bubble:
    """The area between a new coast and the old coast it replaced, both from node a to node b."""
    __slots__ = ("new_ids", "old_ids", "start", "end")

    def __init__(self, new_ids, old_ids, start, end=MAX):
        self.new_ids, self.old_ids, self.start, self.end = new_ids, old_ids, start, end


def find_bubbles(lines, life, starts=None, ends=None):
    """Topology only: which ways make each bubble.

    A dated way N replaces something when an older way that leaves the same first node
    ends when N starts, or lives longer on both sides (N is a change for a while inside
    its range, like 2008-2017 inside 1956-). Then:
    - the new side: N and the next ways with the same start date, until it meets the old side;
    - the old side: the ways active just before that date, from the same first node.
    Returns (bubbles, problems); a problem is (way id, node, message) when the sides never meet.
    """
    if starts is None:
        starts, ends = endpoint_index(lines)
    bubbles, problems, seen = [], [], set()

    def old_before(w, t):
        s, e = life[w]
        return s < t <= e

    for n in lines.values():
        t = life[n.id][0]
        if t == MIN or n.first == n.last:
            continue
        a = n.first
        replaced = [w for w in starts.get(a, []) if w != n.id and old_before(w, t)
                    and (life[w][1] == t or _inside(life[n.id], life[w]))]
        if not replaced:
            # a coast that starts to exist, not a change of the coast. Fine when it goes on
            # from another way; alone at its first node it is a new coast that touches nothing
            if not [w for w in starts.get(a, []) + ends.get(a, []) if w != n.id]:
                problems.append((n.id, a, "the new coast starts from no other coast: "
                                          "start it on a node of the old coast"))
            continue
        # old side: node -> (position on the path, ways up to that node)
        old_nodes, old_ways, cur, used = {a: 0}, [], a, set()
        while len(old_ways) < MAX_PATH:
            nxt = [w for w in starts.get(cur, []) if w not in used and w != n.id and old_before(w, t)]
            if not nxt:
                break
            nxt.sort(key=lambda w: (life[w][1] != t, w))  # the replaced ones first
            w = nxt[0]
            used.add(w)
            old_ways.append(w)
            cur = lines[w].last
            if cur in old_nodes:
                break
            old_nodes[cur] = len(old_ways)
        # new side: ways that start on the same date, until a node of the old side
        new_ways, cur, meet = [], a, None
        while len(new_ways) < MAX_PATH:
            nxt = [w for w in starts.get(cur, []) if w not in new_ways and life[w][0] == t]
            if not nxt:
                break
            w = n.id if n.id in nxt else min(nxt)
            new_ways.append(w)
            cur = lines[w].last
            if cur in old_nodes and old_nodes[cur] > 0:
                meet = cur
                break
        if meet is None:
            # at the end of the new coast, where it should join the old one
            problems.append((n.id, cur, "the new coast does not come back to the old one: "
                                        "join its end to the old coast, or add start_date / end_date"))
            continue
        key = (frozenset(new_ways), frozenset(old_ways[: old_nodes[meet]]))
        if key in seen:
            continue
        seen.add(key)
        # a change inside a longer range ends with the new side; a real replacement stays
        # (when the new coast is replaced later, the next bubble starts from it)
        nested = not any(life[w][1] == t for w in replaced)
        end = life[n.id][1] if nested else MAX
        bubbles.append(Bubble(new_ways, old_ways[: old_nodes[meet]], t, end))
    return bubbles, problems


def chain_coords(ids, coords):
    out = []
    for i, w in enumerate(ids):
        out.extend(coords[w][1 if i else 0:])
    return out


def signed_area(pts):
    return sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:]))


def paint(changed_to_land, start, end, today):
    """What the time slider paints on top of the land of today: (fill, start, end).

    The change (land or water from `start` to `end`) is compared with today:
    - still true today: today already shows it, so paint the other state before `start`;
    - over before today: today shows the old state, so paint the change from start to end.
    """
    if start <= today < end:
        return ("water" if changed_to_land else "land"), MIN, start
    return ("land" if changed_to_land else "water"), start, end


def bubble_feature(b, lines, life, coords, today=MAX):
    """GeoJSON polygon of a bubble, or (None, message) when the ring crosses itself."""
    new = chain_coords(b.new_ids, coords)
    old = chain_coords(b.old_ids, coords)
    ring = new + old[::-1][1:]
    if len(ring) < 4:
        return None, "the old and new coast are the same line"
    poly = Polygon(ring)
    if not poly.is_valid:
        return None, "the old and new coast cross each other: add a node where they cross and split both"
    # land is on the left of each way: walking the new coast then the old one back,
    # counterclockwise means the area is on the land side of the new coast
    gained = signed_area(ring) > 0
    fill, start, end = paint(gained, b.start, b.end, today)
    props = {
        "fill": fill,
        "start_date": date_text(start),
        "end_date": date_text(end),
        "kind": "gained" if gained else "lost",
        "new_way_ids": ",".join(map(str, b.new_ids[:MAX_IDS])),
        "old_way_ids": ",".join(map(str, b.old_ids[:MAX_IDS])),
        "area_km2": round(ring_area_km2([p[0] for p in ring], [p[1] for p in ring]), 6),
    }
    return {"type": "Feature", "geometry": mapping(poly), "properties": props}, None


def dated_rings(lines, life, today):
    """Closed coastline ways with dates: an island (or lake) that appears or goes away.
    They replace no other coast, so they make no bubble, but the land of today has them
    only while they exist. Returns (way id, start, end) of the rings to paint."""
    out = []
    for ln in lines.values():
        if ln.first != ln.last or not ln.dated:
            continue
        s, e = life[ln.id]
        if s == MIN and e == MAX:
            continue
        out.append((ln.id, s, e))
    return out


def ring_feature(wid, start, end, coords, today):
    pts = coords.get(wid, [])
    if len(pts) < 4:
        return None
    poly = Polygon(pts)
    if not poly.is_valid:
        return None
    # land on the left: a counterclockwise ring is an island, a clockwise one a lake
    island = signed_area(pts) > 0
    fill, s, e = paint(island, start, end, today)
    return {"type": "Feature", "geometry": mapping(poly), "properties": {
        "fill": fill,
        "start_date": date_text(s),
        "end_date": date_text(e),
        "kind": "island" if island else "lake",
        "new_way_ids": str(wid),
        "old_way_ids": "",
        "area_km2": round(ring_area_km2([p[0] for p in pts], [p[1] for p in pts]), 6),
    }}


def way_coords(path, way_ids):
    """way id -> [(lon, lat)], only for these ways (one pass over ways, one over nodes)."""
    refs = {}
    for w in osmium.FileProcessor(path, osmium.osm.WAY):
        if w.id in way_ids:
            refs[w.id] = [n.ref for n in w.nodes]
    loc = node_locations(path, {n for r in refs.values() for n in r})
    return {w: [loc[n] for n in r if n in loc] for w, r in refs.items()}


def middle_ways(path, nodes):
    """node -> id of a way that has the node in its middle (not as an end), one pass."""
    out = {}
    if not nodes:
        return out
    for w in osmium.FileProcessor(path, osmium.osm.WAY):
        for nd in list(w.nodes)[1:-1]:
            if nd.ref in nodes and nd.ref not in out:
                out[nd.ref] = w.id
    return out


def issue_feature(type_, ways, node, lonlat, message, lines):
    ids = sorted(ways)
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": list(lonlat)},
        "properties": {
            "issue_id": f"{type_}:{','.join(map(str, ids))}:{node}",
            "type": type_,
            "priority": 2,
            "way_ids": ",".join(str(i) for i in ids[:MAX_IDS]),
            "way_count": len(ids),
            "node_ids": str(node),
            "distance_m": 0.0,
            "area_km2": 0.0,
            "has_dates": any(lines[i].dated for i in ids),
            "message": message,
        },
    }


def cmd_bubbles(pbf, out_bubbles, out_issues, today=None):
    today = parse_date(today) if today else datetime.date.today().timetuple()[:3]
    lines = read_lines(pbf)
    starts, ends = endpoint_index(lines)
    life = lifetimes(lines, starts, ends)
    bubbles, problems = find_bubbles(lines, life, starts, ends)
    rings = dated_rings(lines, life, today)
    need = {w for b in bubbles for w in b.new_ids + b.old_ids} | {r[0] for r in rings}
    coords = way_coords(pbf, need)
    locs = node_locations(pbf, {p[1] for p in problems} | {lines[b.new_ids[0]].first for b in bubbles})
    feats, issues = [], []
    for b in bubbles:
        f, msg = bubble_feature(b, lines, life, coords, today)
        if f:
            feats.append(f)
        else:
            node = lines[b.new_ids[0]].first
            issues.append(issue_feature("bubble_crossing", b.new_ids + b.old_ids, node, locs[node], msg, lines))
    for wid, s, e in rings:
        f = ring_feature(wid, s, e, coords, today)
        if f:
            feats.append(f)
    # a new coast often stops on a node in the middle of the old way: say which one to split
    middle = middle_ways(pbf, {p[1] for p in problems})
    for wid, node, msg in problems:
        if node not in locs:
            continue
        ways = [wid]
        if node in middle and middle[node] != wid:
            ways.append(middle[node])
            msg = f"the new coast touches w{middle[node]} in its middle: split w{middle[node]} at this node"
        issues.append(issue_feature("bubble_open", ways, node, locs[node], msg, lines))
    with open(out_bubbles, "w") as f:
        f.writelines(json.dumps(x) + "\n" for x in feats)
    with open(out_issues, "w") as f:
        f.writelines(json.dumps(x) + "\n" for x in issues)
    kinds = Counter(x["properties"]["kind"] for x in feats)
    log(f"{len(feats)} dated land polygons {dict(kinds)}, {len(issues)} bubble issues")


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "current":
        cmd_current(*sys.argv[2:5])
    elif len(sys.argv) == 4 and sys.argv[1] == "check":
        cmd_check(*sys.argv[2:4])
    elif len(sys.argv) in (5, 6) and sys.argv[1] == "bubbles":
        cmd_bubbles(*sys.argv[2:6])
    else:
        sys.exit(__doc__)

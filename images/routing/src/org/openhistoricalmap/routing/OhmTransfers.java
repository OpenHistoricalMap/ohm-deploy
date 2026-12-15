package org.openhistoricalmap.routing;

import com.graphhopper.reader.ReaderNode;
import com.graphhopper.routing.ev.BooleanEncodedValue;
import com.graphhopper.routing.ev.DecimalEncodedValue;
import com.graphhopper.routing.ev.EdgeIntAccess;
import com.graphhopper.routing.ev.EnumEncodedValue;
import com.graphhopper.routing.ev.RoadEnvironment;
import com.graphhopper.routing.util.EdgeFilter;
import com.graphhopper.routing.util.EncodingManager;
import com.graphhopper.search.KVStorage;
import com.graphhopper.storage.BaseGraph;
import com.graphhopper.storage.NodeAccess;
import com.graphhopper.storage.RAMDirectory;
import com.graphhopper.storage.index.LocationIndexTree;
import com.graphhopper.storage.index.Snap;
import com.graphhopper.util.DistanceCalc;
import com.graphhopper.util.DistanceCalcEarth;
import com.graphhopper.util.EdgeExplorer;
import com.graphhopper.util.EdgeIterator;
import com.graphhopper.util.EdgeIteratorState;
import com.graphhopper.util.FetchMode;
import com.graphhopper.util.PointList;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.Set;
import java.util.List;
import java.util.Map;

/**
 * Transfer edges for the mixed profile (#1476).
 *
 * In OHM a station is a node next to the track and a ferry ends in the water, so
 * streets, railways and ferries almost never share a node. Mappers should not add
 * fake connections, so after the import we add short walking links in the graph:
 *
 * - a railway=station/halt (or public_transport=station) node links the nearest
 *   railway to the nearest street or path, up to STATION_DISTANCE away. Both must
 *   exist at some time while the station does, see addEdges()
 * - an amenity=ferry_terminal node links the nearest ferry to the nearest street
 * - the open end of a ferry line links to the nearest street, up to PORT_DISTANCE
 *
 * A station is often in the middle of a long railway edge, so we split that edge
 * at the closest point. The link gets ohm_transfer=true and a speed that makes it
 * take the walking time plus TRANSFER_SECONDS. Only ohm_mixed.json uses it: all
 * access values stay false, so the other profiles skip it.
 *
 * The Dockerfile patches WaySegmentParser to call addNode() for every node, and
 * GraphHopper.process() to call addEdges() after the import, before the subnetwork
 * and landmark preparation.
 */
public class OhmTransfers {
    public static final String KEY = "ohm_transfer";
    public static final String SPEED_KEY = "ohm_transfer_speed";

    static final double STATION_DISTANCE = 300;
    static final double PORT_DISTANCE = 1000;
    static final double TRANSFER_SECONDS = 5 * 60;
    static final double WALK_KMH = 5;
    // a point this close to the end of an edge uses that end, it does not split the edge
    static final double SAME_POINT = 1;

    private static final Logger LOGGER = LoggerFactory.getLogger(OhmTransfers.class);
    private static final DistanceCalc DIST = DistanceCalcEarth.DIST_EARTH;

    enum Kind {STATION, TERMINAL, PORT}

    record Place(Kind kind, int node, double lat, double lon, String name, String start, String end) {
    }

    private static final List<Place> PLACES = new ArrayList<>();

    public static BooleanEncodedValue createAccess() {
        return new com.graphhopper.routing.ev.SimpleBooleanEncodedValue(KEY, true);
    }

    // 0.05 km/h steps up to 12.75 km/h: a 5 m link must still take about 5 minutes
    public static DecimalEncodedValue createSpeed() {
        return new com.graphhopper.routing.ev.DecimalEncodedValueImpl(SPEED_KEY, 8, 0.05, true);
    }

    /** Called for every OSM node in the second pass, before GraphHopper drops nodes that are not on a way. */
    public static void addNode(ReaderNode node) {
        Kind kind;
        if (node.hasTag("railway", "station", "halt") || node.hasTag("public_transport", "station"))
            kind = Kind.STATION;
        else if (node.hasTag("amenity", "ferry_terminal"))
            kind = Kind.TERMINAL;
        else
            return;
        PLACES.add(new Place(kind, -1, node.getLat(), node.getLon(), node.getTag("name"),
                node.getTag("start_date"), node.getTag("end_date")));
    }

    /** A point where a link starts or ends: a node, or a cut on an edge that is made later. */
    private static final class End {
        int node = -1;
        int edge = -1;
        double along;
        double lat, lon;
    }

    private record Link(End from, End to, Place place) {
    }

    public static void addEdges(BaseGraph graph, EncodingManager em) {
        if (!em.hasEncodedValue(KEY)) {
            LOGGER.info("{} is not in graph.encoded_values, no transfer edges", KEY);
            PLACES.clear();
            return;
        }
        EdgeIntAccess access = graph.getEdgeAccess();
        BooleanEncodedValue transferEnc = em.getBooleanEncodedValue(KEY);
        DecimalEncodedValue transferSpeedEnc = em.getDecimalEncodedValue(SPEED_KEY);
        BooleanEncodedValue railEnc = em.getBooleanEncodedValue(OhmRailParser.ACCESS_KEY);
        BooleanEncodedValue footEnc = em.getBooleanEncodedValue("foot_access");
        DecimalEncodedValue startEnc = em.getDecimalEncodedValue(OhmDateParser.START_KEY);
        DecimalEncodedValue endEnc = em.getDecimalEncodedValue(OhmDateParser.END_KEY);
        EnumEncodedValue<RoadEnvironment> envEnc = em.getEnumEncodedValue(RoadEnvironment.KEY, RoadEnvironment.class);

        EdgeFilter ferry = e -> e.get(envEnc) == RoadEnvironment.FERRY;
        EdgeFilter rail = e -> e.get(railEnc) || e.getReverse(railEnc);
        EdgeFilter street = e -> (e.get(footEnc) || e.getReverse(footEnc)) && !ferry.accept(e);

        addPorts(graph, ferry, street);

        LocationIndexTree index = new LocationIndexTree(graph, new RAMDirectory());
        index.setResolution(300);
        index.setMaxRegionSearch(6);
        index.prepareIndex();

        // 1. find both ends of every link while the graph does not change
        List<Link> links = new ArrayList<>();
        int[] missing = new int[3];
        for (Place p : PLACES) {
            double max = p.kind == Kind.PORT ? PORT_DISTANCE : STATION_DISTANCE;
            // Only link ways that existed at some time while the station did: the
            // nearest street can be from another period (a Roman road next to a
            // 19th century station), and a link to it is never usable.
            double start = OhmDateParser.encodeStart(p.start), end = OhmDateParser.encodeEnd(p.end);
            EdgeFilter sameTime = e -> e.get(startEnc) <= end && e.get(endEnc) >= start;
            End transport = p.kind == Kind.PORT ? nodeEnd(p) :
                    snap(graph, index, p, both(p.kind == Kind.STATION ? rail : ferry, sameTime), max);
            End walk = snap(graph, index, p, both(street, sameTime), max);
            if (transport == null || walk == null) {
                missing[p.kind.ordinal()]++;
                continue;
            }
            links.add(new Link(transport, walk, p));
        }
        index.close();

        // 2. split each edge once at all its cuts
        Map<Integer, List<End>> cuts = new HashMap<>();
        for (Link l : links)
            for (End e : new End[]{l.from, l.to})
                if (e.node < 0)
                    cuts.computeIfAbsent(e.edge, k -> new ArrayList<>()).add(e);
        // OhmStreetNames adds a parallel copy of a way for each name period. Cut the
        // copies at the same points, or the link only connects in one period.
        int nodesBefore = graph.getNodes();
        int copies = 0;
        Set<Integer> done = new HashSet<>();
        EdgeExplorer explorer = graph.createEdgeExplorer();
        for (int edgeId : new ArrayList<>(cuts.keySet())) {
            if (!done.add(edgeId))
                continue;
            EdgeIteratorState edge = graph.getEdgeIteratorState(edgeId, Integer.MIN_VALUE);
            double length = length(edge.fetchWayGeometry(FetchMode.ALL));
            List<Integer> group = new ArrayList<>(List.of(edgeId));
            List<Boolean> reversed = new ArrayList<>(List.of(false));
            EdgeIterator it = explorer.setBaseNode(edge.getBaseNode());
            while (it.next()) {
                if (it.getEdge() == edgeId || it.getAdjNode() != edge.getAdjNode() || !done.add(it.getEdge()))
                    continue;
                EdgeIteratorState copy = graph.getEdgeIteratorState(it.getEdge(), Integer.MIN_VALUE);
                group.add(it.getEdge());
                reversed.add(copy.getBaseNode() != edge.getBaseNode());
            }
            List<End> ends = new ArrayList<>(cuts.get(edgeId));
            for (int i = 1; i < group.size(); i++)
                for (End e : cuts.getOrDefault(group.get(i), List.of())) {
                    if (reversed.get(i))
                        e.along = length - e.along;
                    ends.add(e);
                }
            copies += group.size() - 1;
            List<double[]> points = newNodes(graph, ends);
            for (int i = 0; i < group.size(); i++)
                split(graph, em, group.get(i), points, reversed.get(i), length);
        }

        // 3. add the links
        int[] added = new int[3];
        for (Link l : links) {
            int a = l.from.node, b = l.to.node;
            if (a == b)
                continue;
            NodeAccess na = graph.getNodeAccess();
            double dist = DIST.calcDist(na.getLat(a), na.getLon(a), na.getLat(b), na.getLon(b));
            EdgeIteratorState e = graph.edge(a, b).setDistance(dist);
            int id = e.getEdge();
            transferEnc.setBool(false, id, access, true);
            transferEnc.setBool(true, id, access, true);
            double seconds = dist / (WALK_KMH / 3.6) + TRANSFER_SECONDS;
            double kmh = clamp(dist / seconds * 3.6, transferSpeedEnc);
            transferSpeedEnc.setDecimal(false, id, access, kmh);
            transferSpeedEnc.setDecimal(true, id, access, kmh);
            startEnc.setDecimal(false, id, access, OhmDateParser.encodeStart(l.place.start));
            endEnc.setDecimal(false, id, access, OhmDateParser.encodeEnd(l.place.end));
            String name = l.place.name == null ? "Transfer" : "Transfer at " + l.place.name;
            e.setKeyValues(Map.of(com.graphhopper.util.Parameters.Details.STREET_NAME, new KVStorage.KValue(name)));
            added[l.place.kind.ordinal()]++;
        }
        LOGGER.info("transfer edges: stations {} (no railway or street near {}), ferry terminals {} (missing {}), " +
                        "ports {} (missing {}), split {} edges and {} parallel copies, {} new nodes",
                added[0], missing[0], added[1], missing[1], added[2], missing[2],
                cuts.size(), copies, graph.getNodes() - nodesBefore);
        PLACES.clear();
    }

    /** The open ends of ferry lines: a node with one ferry edge and no street or path. */
    private static void addPorts(BaseGraph graph, EdgeFilter ferry, EdgeFilter street) {
        EdgeExplorer explorer = graph.createEdgeExplorer();
        NodeAccess na = graph.getNodeAccess();
        for (int node = 0; node < graph.getNodes(); node++) {
            int ferries = 0, streets = 0;
            EdgeIterator it = explorer.setBaseNode(node);
            while (it.next()) {
                if (ferry.accept(it)) ferries++;
                else if (street.accept(it)) streets++;
            }
            if (ferries == 1 && streets == 0)
                PLACES.add(new Place(Kind.PORT, node, na.getLat(node), na.getLon(node), null, null, null));
        }
    }

    private static EdgeFilter both(EdgeFilter a, EdgeFilter b) {
        return e -> a.accept(e) && b.accept(e);
    }

    private static End nodeEnd(Place p) {
        End end = new End();
        end.node = p.node;
        end.lat = p.lat;
        end.lon = p.lon;
        return end;
    }

    private static End snap(BaseGraph graph, LocationIndexTree index, Place p, EdgeFilter filter, double max) {
        Snap s = index.findClosest(p.lat, p.lon, filter);
        if (!s.isValid() || s.getQueryDistance() > max)
            return null;
        End end = new End();
        end.lat = s.getSnappedPoint().lat;
        end.lon = s.getSnappedPoint().lon;
        EdgeIteratorState edge = graph.getEdgeIteratorState(s.getClosestEdge().getEdge(), Integer.MIN_VALUE);
        PointList pl = edge.fetchWayGeometry(FetchMode.ALL);
        // distance from the edge's base node to the snapped point
        double along = 0;
        int seg = Math.min(s.getWayIndex(), pl.size() - 2);
        for (int i = 0; i < seg; i++)
            along += DIST.calcDist(pl.getLat(i), pl.getLon(i), pl.getLat(i + 1), pl.getLon(i + 1));
        along += DIST.calcDist(pl.getLat(seg), pl.getLon(seg), end.lat, end.lon);
        double length = length(pl);
        if (along <= SAME_POINT)
            end.node = edge.getBaseNode();
        else if (length - along <= SAME_POINT)
            end.node = edge.getAdjNode();
        else {
            end.edge = edge.getEdge();
            end.along = along;
        }
        return end;
    }

    /** Make one node per cut point, merging cuts at the same point. Returns {along, node}, sorted by along. */
    private static List<double[]> newNodes(BaseGraph graph, List<End> ends) {
        ends.sort((x, y) -> Double.compare(x.along, y.along));
        List<double[]> points = new ArrayList<>();
        NodeAccess na = graph.getNodeAccess();
        for (End e : ends) {
            if (!points.isEmpty() && e.along - points.get(points.size() - 1)[0] <= SAME_POINT) {
                e.node = (int) points.get(points.size() - 1)[1];
                continue;
            }
            int node = graph.getNodes();
            na.setNode(node, e.lat, e.lon);
            e.node = node;
            points.add(new double[]{e.along, node});
        }
        return points;
    }

    /**
     * Cut an edge at the given points (distance from the base node of the first edge of
     * the group). The new pieces copy the edge's values, and the old edge loses all of
     * them, so no profile routes on it any more.
     */
    private static void split(BaseGraph graph, EncodingManager em, int edgeId, List<double[]> points,
                              boolean reversed, double length) {
        EdgeIteratorState edge = graph.getEdgeIteratorState(edgeId, Integer.MIN_VALUE);
        PointList pl = edge.fetchWayGeometry(FetchMode.ALL);
        List<double[]> cuts = new ArrayList<>();
        for (double[] p : points)
            cuts.add(new double[]{reversed ? length - p[0] : p[0], p[1]});
        cuts.sort((x, y) -> Double.compare(x[0], y[0]));

        int from = edge.getBaseNode();
        int cut = 0;
        double walked = 0;
        PointList pillars = new PointList();
        for (int i = 0; i < pl.size() - 1; i++) {
            double segment = DIST.calcDist(pl.getLat(i), pl.getLon(i), pl.getLat(i + 1), pl.getLon(i + 1));
            while (cut < cuts.size() && cuts.get(cut)[0] <= walked + segment) {
                int to = (int) cuts.get(cut)[1];
                addPiece(graph, edge, from, to, pillars);
                from = to;
                pillars = new PointList();
                cut++;
            }
            walked += segment;
            if (i + 1 < pl.size() - 1)
                pillars.add(pl.getLat(i + 1), pl.getLon(i + 1));
        }
        addPiece(graph, edge, from, edge.getAdjNode(), pillars);
        edge.setFlags(em.createEdgeFlags());
    }

    private static double length(PointList pl) {
        double length = 0;
        for (int i = 0; i < pl.size() - 1; i++)
            length += DIST.calcDist(pl.getLat(i), pl.getLon(i), pl.getLat(i + 1), pl.getLon(i + 1));
        return length;
    }

    private static void addPiece(BaseGraph graph, EdgeIteratorState original, int from, int to, PointList pillars) {
        if (from == to)
            return;
        NodeAccess na = graph.getNodeAccess();
        EdgeIteratorState piece = graph.edge(from, to).copyPropertiesFrom(original);
        piece.setWayGeometry(pillars);
        double dist = 0;
        double lat = na.getLat(from), lon = na.getLon(from);
        for (int i = 0; i < pillars.size(); i++) {
            dist += DIST.calcDist(lat, lon, pillars.getLat(i), pillars.getLon(i));
            lat = pillars.getLat(i);
            lon = pillars.getLon(i);
        }
        dist += DIST.calcDist(lat, lon, na.getLat(to), na.getLon(to));
        piece.setDistance(dist);
    }

    private static double clamp(double kmh, DecimalEncodedValue enc) {
        return Math.max(enc.getSmallestNonZeroValue(), Math.min(kmh, enc.getMaxStorableDecimal()));
    }
}

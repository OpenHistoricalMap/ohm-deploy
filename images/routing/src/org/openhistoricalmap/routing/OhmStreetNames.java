package org.openhistoricalmap.routing;

import com.graphhopper.reader.ReaderElement;
import com.graphhopper.reader.ReaderRelation;
import com.graphhopper.reader.ReaderWay;

import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeSet;

/**
 * Names unnamed ways from their type=street relations (#1461). A street can change
 * its name over time, so a way can be in several street relations with different
 * dates. We import one copy of the way for each period, with the name of that period
 * and the dates of that period. The date filter then picks the right copy.
 * <p>
 * Only the graph gets the copies, the OHM data does not change. Where no relation
 * covers a period, the copy keeps the way's own name tag, if it has one.
 */
public final class OhmStreetNames {
    /** Decimal years set on the copies. OhmDateParser reads them before start_date/end_date. */
    public static final String START_TAG = "ohm:start_decimal";
    public static final String END_TAG = "ohm:end_decimal";
    private static final String COPY_TAG = "ohm:street_copy";

    // Dates are days. OhmDate gives the middle of the day, so we work with half-open
    // intervals [first day - half a day, last day + half a day) and go back at the end.
    private static final double HALF_DAY = 0.5 / 366;

    private static final Map<Long, List<Period>> PERIODS_BY_WAY = new HashMap<>();

    private record Period(double start, double end, String name) {
    }

    private OhmStreetNames() {
    }

    /** Called for every relation in the first pass, before any way is imported. */
    public static synchronized void addRelation(ReaderRelation relation) {
        if (!relation.hasTag("type", "street", "associatedStreet"))
            return;
        String name = relation.getTag("name");
        if (name == null || name.isBlank())
            return;
        Period period = new Period(start(relation), end(relation), name.trim());
        if (!(period.start < period.end))
            return;
        for (ReaderRelation.Member member : relation.getMembers()) {
            if (member.getType() != ReaderElement.Type.WAY)
                continue;
            String role = member.getRole();
            if (role != null && !role.isEmpty() && !role.equals("street"))
                continue;
            PERIODS_BY_WAY.computeIfAbsent(member.getRef(), k -> new ArrayList<>(1)).add(period);
        }
    }

    /**
     * Returns the copies to import instead of the way, or null to import the way as it is.
     */
    public static synchronized List<ReaderWay> copies(ReaderWay way) {
        if (way.hasTag(COPY_TAG))
            return null;
        List<Period> periods = PERIODS_BY_WAY.get(way.getId());
        if (periods == null)
            return null;
        String wayName = way.getTag("name");
        if (wayName != null && wayName.isBlank())
            wayName = null;

        double wayStart = start(way), wayEnd = end(way);
        if (!(wayStart < wayEnd))
            return null;

        // Cut the life of the way at every start and end of its relations
        TreeSet<Double> cuts = new TreeSet<>();
        cuts.add(wayStart);
        cuts.add(wayEnd);
        for (Period p : periods) {
            if (p.start > wayStart && p.start < wayEnd)
                cuts.add(p.start);
            if (p.end > wayStart && p.end < wayEnd)
                cuts.add(p.end);
        }

        // Name each piece, then join neighbours with the same name
        List<Period> pieces = new ArrayList<>();
        Double from = null;
        for (double to : cuts) {
            // HALF_DAY is a bit short in a 365-day year, so two relations that follow each
            // other leave a gap of a few minutes. It holds no midday, so skip it.
            if (from != null && to - from > HALF_DAY) {
                String name = nameAt(periods, from, to);
                if (name == null)
                    name = wayName;
                Period last = pieces.isEmpty() ? null : pieces.get(pieces.size() - 1);
                if (last != null && same(last.name, name))
                    pieces.set(pieces.size() - 1, new Period(last.start, to, name));
                else
                    pieces.add(new Period(from, to, name));
            }
            from = to;
        }
        if (pieces.size() == 1 && same(pieces.get(0).name, wayName))
            return null;

        List<ReaderWay> result = new ArrayList<>(pieces.size());
        for (Period piece : pieces) {
            ReaderWay copy = new ReaderWay(way.getId());
            copy.getNodes().addAll(way.getNodes());
            copy.setTags(new LinkedHashMap<>(way.getTags()));
            if (piece.name == null)
                copy.removeTag("name");
            else
                copy.setTag("name", piece.name);
            copy.setTag(COPY_TAG, true);
            copy.setTag(START_TAG, piece.start + HALF_DAY);
            copy.setTag(END_TAG, piece.end - HALF_DAY);
            result.add(copy);
        }
        return result;
    }

    /** The relation that covers [from, to). If several do, the one that started last. */
    private static String nameAt(List<Period> periods, double from, double to) {
        Period best = null;
        for (Period p : periods)
            if (p.start <= from && p.end >= to && (best == null || p.start > best.start))
                best = p;
        return best == null ? null : best.name;
    }

    private static boolean same(String a, String b) {
        return a == null ? b == null : a.equals(b);
    }

    private static double start(ReaderElement e) {
        double d = OhmDate.toDecimal(e.getTag("start_date"), false);
        return Double.isNaN(d) ? Double.NEGATIVE_INFINITY : d - HALF_DAY;
    }

    private static double end(ReaderElement e) {
        double d = OhmDate.toDecimal(e.getTag("end_date"), true);
        return Double.isNaN(d) ? Double.POSITIVE_INFINITY : d + HALF_DAY;
    }
}

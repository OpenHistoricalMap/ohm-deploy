package org.openhistoricalmap.routing;

import com.graphhopper.reader.ReaderWay;
import com.graphhopper.routing.ev.DecimalEncodedValue;
import com.graphhopper.routing.ev.DecimalEncodedValueImpl;
import com.graphhopper.routing.ev.EdgeIntAccess;
import com.graphhopper.routing.util.parsers.TagParser;
import com.graphhopper.storage.IntsRef;

/**
 * Stores the validity interval of each way as two decimal years. A missing or
 * malformed start_date means "since always", a missing or malformed end_date
 * means "still exists", so undated ways are routable at any date.
 */
public class OhmDateParser implements TagParser {
    public static final String START_KEY = "ohm_start";
    public static final String END_KEY = "ohm_end";

    // 1/512 year (~0.7 days) is exact in binary, so minStorableValue passes the
    // factor check. 22 bits cover -6000 .. ~2190; the max value means infinity and
    // larger finite values are clamped by setDecimal. A step under one day keeps
    // the days apart: start rounds down and end rounds up, so the first and last
    // day are always included and the day before or after is not.
    private static final int BITS = 22;
    private static final double MIN_YEAR = -6000;
    private static final double FACTOR = 1.0 / 512;

    private final DecimalEncodedValue startEnc;
    private final DecimalEncodedValue endEnc;

    public OhmDateParser(DecimalEncodedValue startEnc, DecimalEncodedValue endEnc) {
        this.startEnc = startEnc;
        this.endEnc = endEnc;
    }

    public static DecimalEncodedValue createStart() {
        return new DecimalEncodedValueImpl(START_KEY, BITS, MIN_YEAR, FACTOR, false, false, true);
    }

    public static DecimalEncodedValue createEnd() {
        return new DecimalEncodedValueImpl(END_KEY, BITS, MIN_YEAR, FACTOR, false, false, true);
    }

    @Override
    public void handleWayTags(int edgeId, EdgeIntAccess edgeIntAccess, ReaderWay way, IntsRef relationFlags) {
        // Copies made by OhmStreetNames carry their dates as decimal years
        Object startCopy = way.getTag(OhmStreetNames.START_TAG, null);
        Object endCopy = way.getTag(OhmStreetNames.END_TAG, null);
        double start = startCopy instanceof Double d ? d : OhmDate.toDecimal(way.getTag("start_date", null), false);
        double end = endCopy instanceof Double d ? d : OhmDate.toDecimal(way.getTag("end_date", null), true);

        startEnc.setDecimal(false, edgeId, edgeIntAccess,
                Double.isNaN(start) || start < MIN_YEAR ? MIN_YEAR : step(start, false));
        endEnc.setDecimal(false, edgeId, edgeIntAccess,
                Double.isNaN(end) || Double.isInfinite(end) ? Double.POSITIVE_INFINITY : Math.max(MIN_YEAR, step(end, true)));
    }

    /** The stored start for a start_date tag, used by OhmTransfers for its links */
    static double encodeStart(String startDate) {
        double start = OhmDate.toDecimal(startDate, false);
        return Double.isNaN(start) || start < MIN_YEAR ? MIN_YEAR : step(start, false);
    }

    /** The stored end for an end_date tag, used by OhmTransfers for its links */
    static double encodeEnd(String endDate) {
        double end = OhmDate.toDecimal(endDate, true);
        return Double.isNaN(end) || Double.isInfinite(end) ? Double.POSITIVE_INFINITY : Math.max(MIN_YEAR, step(end, true));
    }

    private static double step(double value, boolean up) {
        double steps = (value - MIN_YEAR) / FACTOR;
        return MIN_YEAR + (up ? Math.ceil(steps) : Math.floor(steps)) * FACTOR;
    }
}

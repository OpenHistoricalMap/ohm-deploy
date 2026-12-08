package org.openhistoricalmap.routing;

import com.graphhopper.reader.ReaderWay;
import com.graphhopper.routing.ev.DecimalEncodedValue;
import com.graphhopper.routing.ev.DecimalEncodedValueImpl;
import com.graphhopper.routing.ev.EdgeIntAccess;
import com.graphhopper.routing.util.FerrySpeedCalculator;
import com.graphhopper.routing.util.parsers.TagParser;
import com.graphhopper.storage.IntsRef;

/**
 * Ferry speed taken straight from the duration tag. GraphHopper's ferry_speed
 * adds 40% for waiting time and stores 2 km/h steps, which is fine for modern
 * ferries but wrong for sailing ships that make 5-10 km/h over weeks. Here
 * duration means the whole trip, so we keep the speed as it is.
 *
 * The speed is stored per direction, and oneway=yes/-1 sets the other direction
 * to 0 (not routable). Sailing routes often go out and back by different paths,
 * e.g. the Carrera de Indias went out by the Canaries and back by the Azores.
 */
public class OhmFerrySpeedParser implements TagParser {
    public static final String KEY = "ohm_ferry_speed";

    // 0.25 km/h steps up to 63.75 km/h
    private static final int BITS = 8;
    private static final double FACTOR = 0.25;
    // same fallbacks as GraphHopper when there is no duration tag
    private static final double SHORT_FERRY_SPEED = 1;
    private static final double DEFAULT_SPEED = 6;

    private final DecimalEncodedValue speedEnc;

    public OhmFerrySpeedParser(DecimalEncodedValue speedEnc) {
        this.speedEnc = speedEnc;
    }

    public static DecimalEncodedValue create() {
        return new DecimalEncodedValueImpl(KEY, BITS, FACTOR, true);
    }

    @Override
    public void handleWayTags(int edgeId, EdgeIntAccess edgeIntAccess, ReaderWay way, IntsRef relationFlags) {
        if (!FerrySpeedCalculator.isFerry(way))
            return;
        // OSMReader sets speed_from_duration (km/h) for ferries with a valid duration tag
        double speed = way.getTag("speed_from_duration", Double.NaN);
        if (Double.isNaN(speed))
            speed = way.getTag("edge_distance", 0.0) < 500 ? SHORT_FERRY_SPEED : DEFAULT_SPEED;
        speed = Math.max(speedEnc.getSmallestNonZeroValue(), Math.min(speed, speedEnc.getMaxStorableDecimal()));
        boolean forward = !way.hasTag("oneway", "-1");
        boolean backward = !way.hasTag("oneway", "yes", "true", "1");
        speedEnc.setDecimal(false, edgeId, edgeIntAccess, forward ? speed : 0);
        speedEnc.setDecimal(true, edgeId, edgeIntAccess, backward ? speed : 0);
    }
}

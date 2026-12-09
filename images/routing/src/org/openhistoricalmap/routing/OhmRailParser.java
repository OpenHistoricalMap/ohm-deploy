package org.openhistoricalmap.routing;

import com.graphhopper.reader.ReaderWay;
import com.graphhopper.routing.ev.BooleanEncodedValue;
import com.graphhopper.routing.ev.DecimalEncodedValue;
import com.graphhopper.routing.ev.DecimalEncodedValueImpl;
import com.graphhopper.routing.ev.EdgeIntAccess;
import com.graphhopper.routing.ev.MaxSpeed;
import com.graphhopper.routing.ev.SimpleBooleanEncodedValue;
import com.graphhopper.routing.util.parsers.OSMMaxSpeedParser;
import com.graphhopper.routing.util.parsers.TagParser;
import com.graphhopper.storage.IntsRef;

import java.util.Map;

/**
 * Rail access and speed for the train and mixed profiles (#1474).
 *
 * GraphHopper drops railway ways on import, so the Dockerfile patches
 * OSMParsers.acceptWay to also keep the ways where isRail() is true.
 * Ways that are only rail (no highway tag) get no car or foot access,
 * so the car, foot, horse and carriage profiles do not use them.
 *
 * The speed is an average with stops, not the top speed: 70% of maxspeed,
 * or a default for the railway type when there is no maxspeed.
 * oneway=yes/-1 blocks the other direction.
 */
public class OhmRailParser implements TagParser {
    public static final String ACCESS_KEY = "ohm_rail_access";
    public static final String SPEED_KEY = "ohm_rail_speed";

    // average km/h when there is no maxspeed tag
    private static final Map<String, Double> DEFAULT_SPEED = Map.of(
            "rail", 50.0,
            "narrow_gauge", 30.0,
            "light_rail", 35.0,
            "subway", 35.0,
            "tram", 15.0,
            "monorail", 35.0,
            "funicular", 10.0,
            "preserved", 30.0);
    private static final double MAXSPEED_TO_AVERAGE = 0.7;

    private final BooleanEncodedValue accessEnc;
    private final DecimalEncodedValue speedEnc;

    public OhmRailParser(BooleanEncodedValue accessEnc, DecimalEncodedValue speedEnc) {
        this.accessEnc = accessEnc;
        this.speedEnc = speedEnc;
    }

    public static BooleanEncodedValue createAccess() {
        return new SimpleBooleanEncodedValue(ACCESS_KEY, true);
    }

    // 2.5 km/h steps up to 157.5 km/h
    public static DecimalEncodedValue createSpeed() {
        return new DecimalEncodedValueImpl(SPEED_KEY, 6, 2.5, false);
    }

    /** Railway types we route on. Lifecycle values (abandoned, disused, razed, ...) are left out. */
    public static boolean isRail(ReaderWay way) {
        String railway = way.getTag("railway");
        return railway != null && DEFAULT_SPEED.containsKey(railway);
    }

    @Override
    public void handleWayTags(int edgeId, EdgeIntAccess edgeIntAccess, ReaderWay way, IntsRef relationFlags) {
        if (!isRail(way))
            return;
        double speed = OSMMaxSpeedParser.parseMaxspeedString(way.getTag("maxspeed"));
        if (speed == MaxSpeed.MAXSPEED_MISSING || speed == OSMMaxSpeedParser.MAXSPEED_NONE)
            speed = DEFAULT_SPEED.get(way.getTag("railway"));
        else
            speed *= MAXSPEED_TO_AVERAGE;
        speed = Math.max(speedEnc.getSmallestNonZeroValue(), Math.min(speed, speedEnc.getMaxStorableDecimal()));
        speedEnc.setDecimal(false, edgeId, edgeIntAccess, speed);
        accessEnc.setBool(false, edgeId, edgeIntAccess, !way.hasTag("oneway", "-1"));
        accessEnc.setBool(true, edgeId, edgeIntAccess, !way.hasTag("oneway", "yes", "true", "1"));
    }
}

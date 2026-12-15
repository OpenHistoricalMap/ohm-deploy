package org.openhistoricalmap.routing;

import com.graphhopper.routing.ev.DefaultImportRegistry;
import com.graphhopper.routing.ev.ImportUnit;

/**
 * Adds the ohm_start/ohm_end, ohm_ferry_speed, ohm_rail_access/ohm_rail_speed and ohm_transfer/ohm_transfer_speed
 * encoded values. Enable them with
 * graph.encoded_values: ..., ohm_start, ohm_end, ohm_ferry_speed, ohm_rail_access, ohm_rail_speed, ohm_transfer, ohm_transfer_speed
 */
public class OhmImportRegistry extends DefaultImportRegistry {
    @Override
    public ImportUnit createImportUnit(String name) {
        if (OhmDateParser.START_KEY.equals(name))
            return ImportUnit.create(name, props -> OhmDateParser.createStart(),
                    (lookup, props) -> new OhmDateParser(
                            lookup.getDecimalEncodedValue(OhmDateParser.START_KEY),
                            lookup.getDecimalEncodedValue(OhmDateParser.END_KEY)),
                    OhmDateParser.END_KEY);
        if (OhmDateParser.END_KEY.equals(name))
            return ImportUnit.create(name, props -> OhmDateParser.createEnd(), null);
        if (OhmFerrySpeedParser.KEY.equals(name))
            return ImportUnit.create(name, props -> OhmFerrySpeedParser.create(),
                    (lookup, props) -> new OhmFerrySpeedParser(
                            lookup.getDecimalEncodedValue(OhmFerrySpeedParser.KEY)));
        if (OhmRailParser.ACCESS_KEY.equals(name))
            return ImportUnit.create(name, props -> OhmRailParser.createAccess(),
                    (lookup, props) -> new OhmRailParser(
                            lookup.getBooleanEncodedValue(OhmRailParser.ACCESS_KEY),
                            lookup.getDecimalEncodedValue(OhmRailParser.SPEED_KEY)),
                    OhmRailParser.SPEED_KEY);
        if (OhmRailParser.SPEED_KEY.equals(name))
            return ImportUnit.create(name, props -> OhmRailParser.createSpeed(), null);
        // set by OhmTransfers after the import, there is no tag parser
        if (OhmTransfers.KEY.equals(name))
            return ImportUnit.create(name, props -> OhmTransfers.createAccess(), null, OhmTransfers.SPEED_KEY);
        if (OhmTransfers.SPEED_KEY.equals(name))
            return ImportUnit.create(name, props -> OhmTransfers.createSpeed(), null);
        return super.createImportUnit(name);
    }
}

# GraphHopper with the OHM date plugin from src/
FROM maven:3.9-eclipse-temurin-21-noble AS build
ARG GRAPHHOPPER_VERSION=11.1
RUN git clone --quiet --depth 1 --branch ${GRAPHHOPPER_VERSION} https://github.com/graphhopper/graphhopper.git /gh
# The date conversion must match the tiler, so fail the build if the test fails
COPY src/ /build/src/
COPY test/ /build/test/
RUN javac -d /build/test-out /build/src/org/openhistoricalmap/routing/OhmDate.java /build/test/OhmDateTest.java \
 && java -cp /build/test-out OhmDateTest \
 && mkdir -p /gh/core/src/main/java/org/openhistoricalmap \
 && cp -r /build/src/org/openhistoricalmap/routing /gh/core/src/main/java/org/openhistoricalmap/
WORKDIR /gh
# Register the OHM encoded values. There is no config hook for this, so patch the
# one place where the server creates GraphHopper, and fail if the patch did nothing.
RUN F=web-bundle/src/main/java/com/graphhopper/http/GraphHopperManaged.java \
 && sed -i 's|^        graphHopper.init(configuration);|        graphHopper.setImportRegistry(new org.openhistoricalmap.routing.OhmImportRegistry());\n        graphHopper.init(configuration);|' $F \
 && grep -q OhmImportRegistry $F
# GraphHopper drops railway ways on import. Keep the ones OhmRailParser routes on (#1474).
RUN F=core/src/main/java/com/graphhopper/routing/util/OSMParsers.java \
 && sed -i 's|^    public boolean acceptWay(ReaderWay way) {|&\n        if (org.openhistoricalmap.routing.OhmRailParser.isRail(way)) return true;|' $F \
 && grep -q OhmRailParser $F
# Name unnamed ways from their type=street relations, one copy per name period (#1461).
# Relations are read in the first pass, so the names are ready when the ways are imported.
RUN F=core/src/main/java/com/graphhopper/reader/osm/OSMReader.java \
 && sed -i 's|^    protected void preprocessRelations(ReaderRelation relation) {|&\n        org.openhistoricalmap.routing.OhmStreetNames.addRelation(relation);|' $F \
 && grep -q OhmStreetNames $F \
 && F=core/src/main/java/com/graphhopper/reader/osm/WaySegmentParser.java \
 && sed -i 's|^            List<SegmentNode> segment = new ArrayList<>(way.getNodes().size());|            List<ReaderWay> ohmCopies = org.openhistoricalmap.routing.OhmStreetNames.copies(way);\n            if (ohmCopies != null) {\n                for (ReaderWay copy : ohmCopies)\n                    handleWay(copy);\n                return;\n            }\n&|' $F \
 && grep -q OhmStreetNames $F
# Transfer edges for mixed (#1476): remember stations and ferry terminals while the nodes
# are read (before nodes off the ways are dropped), and add the links after the import,
# before the subnetwork and landmark preparation.
RUN F=core/src/main/java/com/graphhopper/reader/osm/WaySegmentParser.java \
 && sed -i 's|^        public void handleNode(ReaderNode node) {|&\n            org.openhistoricalmap.routing.OhmTransfers.addNode(node);|' $F \
 && [ "$(grep -c OhmTransfers $F)" = 1 ] \
 && F=core/src/main/java/com/graphhopper/GraphHopper.java \
 && sed -i 's|^            postImportOSM();|&\n            org.openhistoricalmap.routing.OhmTransfers.addEdges(baseGraph, encodingManager);|' $F \
 && [ "$(grep -c OhmTransfers $F)" = 1 ]
RUN mvn -q -B -DskipTests -pl web -am package \
 && cp "$(ls web/target/graphhopper-web-*.jar | grep -v -e sources -e javadoc | head -1)" /graphhopper.jar
# A graph only loads with the same profiles and encoded values it was built with,
# so tag graphs with a hash of everything that changes them
COPY config/ /build/config/
RUN cat /build/config/* core/src/main/java/org/openhistoricalmap/routing/*.java \
    | { cat; echo "${GRAPHHOPPER_VERSION}"; } | sha256sum | cut -c1-12 > /graph-version

# noble = Ubuntu 24.04 (Python 3.12), which has osmium wheels
FROM eclipse-temurin:21-jre-noble
RUN apt-get update \
 && apt-get install -y --no-install-recommends curl python3 python3-venv libexpat1 \
 && rm -rf /var/lib/apt/lists/* \
 && python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir osmium==4.0.2
ENV PATH=/opt/venv/bin:$PATH \
    DATA_DIR=/data \
    JAVA_OPTS="-Xmx4g"
WORKDIR /app
COPY --from=build /graphhopper.jar /app/graphhopper.jar
COPY --from=build /graph-version /app/graph-version
COPY config/ /app/config/
COPY scripts/ /app/scripts/
COPY web/ /app/web/
RUN chmod +x /app/scripts/*.sh
EXPOSE 8989
CMD ["/app/scripts/start.sh"]

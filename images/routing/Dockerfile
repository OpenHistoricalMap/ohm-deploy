# GraphHopper with the OHM classes, from the OHM fork (branch ohm)
FROM maven:3.10.2-eclipse-temurin-25-noble AS build
ARG GRAPHHOPPER_REPO=https://github.com/OpenHistoricalMap/graphhopper.git
ARG GRAPHHOPPER_SHA=982ce749598573608b8cc921931877e7ff2db4e3
WORKDIR /gh
RUN git init --quiet \
 && git fetch --quiet --depth 1 ${GRAPHHOPPER_REPO} ${GRAPHHOPPER_SHA} \
 && git checkout --quiet FETCH_HEAD
# The date conversion must match the tiler, so fail the build if the test fails
RUN javac -d /tmp/test core/src/main/java/org/openhistoricalmap/routing/OhmDate.java ohm/test/OhmDateTest.java \
 && java -cp /tmp/test OhmDateTest
RUN mvn -q -B -DskipTests -pl web -am package \
 && cp "$(ls web/target/graphhopper-web-*.jar | grep -v -e sources -e javadoc -e original | head -1)" /graphhopper.jar
# A graph only loads with the same profiles and encoded values it was built with,
# so tag graphs with a hash of everything that changes them
COPY config/ /build/config/
RUN cat /build/config/* | { cat; echo "${GRAPHHOPPER_SHA}"; } | sha256sum | cut -c1-12 > /graph-version

# noble = Ubuntu 24.04 (Python 3.12), which has osmium wheels
FROM eclipse-temurin:25-jre-noble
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

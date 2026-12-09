#!/usr/bin/env bash
# Build coastline-ohm.pmtiles for the coastline editor and publish it.
# OHM data only, no OSM fill. It does not touch the land polygons zip, so it can
# run after build.sh in the same pod or as its own job.
#
# Layers:
#   coastlines       natural=coastline ways with dangling ends and boundary relations
#   land             osmcoastline land polygons from OHM only
#   issues           coastline issues (scripts/coastline_features.py)
#   issue_index      one point per issue, zoom 0 only (the editor issue list)
#   pipeline_errors  raw osmcoastline errors
#   land_dated       land that changed: polygons between an old and a new coast, with dates
#
# Also writes coastline-issues.json with the count per issue type and priority.
#
# Steps: planet -> coastline ways + boundary relations -> osmcoastline -> features -> tippecanoe -> S3
set -euo pipefail
source "$(dirname "$0")/common.sh"

PMTILES_NAME=${PMTILES_NAME:-coastline-ohm.pmtiles}
ISSUES_NAME=${ISSUES_NAME:-coastline-issues.json}
PMTILES_MAX_ZOOM=${PMTILES_MAX_ZOOM:-12}
# Coastline lines start at this zoom, issues are shown from zoom 0
COASTLINES_MIN_ZOOM=${COASTLINES_MIN_ZOOM:-4}

mkdir -p "$DATA_DIR" "$OUT_DIR"
work=$DATA_DIR/pmtiles-work
rm -rf "$work" && mkdir -p "$work"

# Reuse the planet from build.sh when it is there
if [ -n "${PLANET_URL:-}" ]; then
  log "downloading $PLANET_URL"
  curl -fsSL -A "$USER_AGENT" -o "$PLANET_FILE" "$PLANET_URL"
elif [ ! -f "$PLANET_FILE" ]; then
  download_planet
else
  log "using $PLANET_FILE"
fi

log "filtering natural=coastline and boundary=administrative"
osmium tags-filter "$PLANET_FILE" w/natural=coastline -o "$work/coastline.osm.pbf" --overwrite
osmium tags-filter "$PLANET_FILE" r/boundary=administrative -R -o "$work/boundaries.osm.pbf" --overwrite

# osmcoastline gets only the coast of today; all eras stay in the coastlines layer
log "keeping the coastlines of today (dated_coastlines.py)"
current_coastlines "$work/coastline.osm.pbf" "$work/coastline-current.osm.pbf"

# Exit codes: 0 ok, 1 warnings, 2 errors (output still usable), 3 fatal
log "running osmcoastline"
rc=0
osmcoastline "$work/coastline-current.osm.pbf" \
  --output-database="$work/coastline.db" \
  --output-polygons=land \
  --srs=4326 \
  --max-points="$MAX_POINTS" \
  --overwrite || rc=$?
[ "$rc" -le 2 ] || { log "osmcoastline failed with rc=$rc"; exit 1; }

log "exporting land and osmcoastline errors"
ogr2ogr -f GeoJSONSeq "$work/land.geojsonseq" "$work/coastline.db" land_polygons
: > "$work/pipeline_errors.geojsonseq"
for kind in point line; do
  ogr2ogr -f GeoJSONSeq "$work/errors_$kind.geojsonseq" "$work/coastline.db" \
    -dialect SQLite -sql "SELECT *, '$kind' AS geom_type FROM error_${kind}s"
  cat "$work/errors_$kind.geojsonseq" >> "$work/pipeline_errors.geojsonseq"
done

log "building coastline and issue features"
python3 -I "$APP_DIR/scripts/coastline_features.py" \
  "$work/coastline.osm.pbf" "$work/boundaries.osm.pbf" "$work/pipeline_errors.geojsonseq" "$work"

log "building dated land and date issues"
python3 -I "$APP_DIR/scripts/dated_coastlines.py" bubbles \
  "$work/coastline.osm.pbf" "$work/land_dated.geojsonseq" "$work/bubble_issues.geojsonseq"
python3 -I "$APP_DIR/scripts/dated_coastlines.py" check \
  "$work/coastline.osm.pbf" "$work/date_issues.geojsonseq"
cat "$work/bubble_issues.geojsonseq" "$work/date_issues.geojsonseq" >> "$work/issues.geojsonseq"
# add the date issues to the counts per type
jq -s 'map(.properties.type) | group_by(.) | map({(.[0]): length}) | add // {}' \
  "$work/bubble_issues.geojsonseq" "$work/date_issues.geojsonseq" > "$work/date-counts.json"
jq --slurpfile d "$work/date-counts.json" \
  --argjson bubbles "$(wc -l < "$work/land_dated.geojsonseq")" \
  '.by_type += $d[0] | .issues += ($d[0] | add // 0)
   | .by_type_priority += ($d[0] | with_entries(.value = {"2": .value})) | .land_dated = $bubbles' \
  "$work/issues-summary.json" > "$work/issues-summary.tmp" && mv "$work/issues-summary.tmp" "$work/issues-summary.json"

ways=$(jq -r '.coastline_ways' "$work/issues-summary.json")
if [ "${ways:-0}" -lt 1 ]; then
  log "no coastline ways, not publishing"
  exit 1
fi

# tippecanoe flags are for the whole file, so build one file per layer and join them
log "running tippecanoe"
tip() { tippecanoe --force --quiet -z"$PMTILES_MAX_ZOOM" "$@"; }
tip -o "$work/coastlines.pmtiles" -l coastlines -Z"$COASTLINES_MIN_ZOOM" \
  --no-feature-limit --no-tile-size-limit "$work/coastlines.geojsonseq"
tip -o "$work/land.pmtiles" -l land -Z0 --drop-densest-as-needed "$work/land.geojsonseq"
tip -o "$work/land_dated.pmtiles" -l land_dated -Z0 \
  --no-feature-limit --no-tile-size-limit "$work/land_dated.geojsonseq"
tip -o "$work/issues.pmtiles" -l issues -Z0 -r1 \
  --no-feature-limit --no-tile-size-limit "$work/issues.geojsonseq"
tip -o "$work/pipeline_errors.pmtiles" -l pipeline_errors -Z0 -r1 \
  --no-feature-limit --no-tile-size-limit "$work/pipeline_errors.geojsonseq"
# one point per issue in the zoom 0 tile, so the editor can list all issues of the world
# (short issue lines are dropped at zoom 0)
jq -c '.geometry |= {type: "Point", coordinates: (
    if .type == "Point" then .coordinates
    elif .type == "LineString" then .coordinates[(.coordinates | length / 2 | floor)]
    elif .type == "Polygon" or .type == "MultiLineString" then .coordinates[0][0]
    elif .type == "MultiPolygon" then .coordinates[0][0][0]
    else [0, 0] end)}' "$work/issues.geojsonseq" > "$work/issue_index.geojsonseq"
tippecanoe --force --quiet -Z0 -z0 -r1 -l issue_index \
  --no-feature-limit --no-tile-size-limit -o "$work/issue_index.pmtiles" "$work/issue_index.geojsonseq"

tile-join --force --no-tile-size-limit -o "$OUT_DIR/$PMTILES_NAME.tmp.pmtiles" \
  "$work/coastlines.pmtiles" "$work/land.pmtiles" "$work/land_dated.pmtiles" "$work/issues.pmtiles" \
  "$work/pipeline_errors.pmtiles" "$work/issue_index.pmtiles"
mv "$OUT_DIR/$PMTILES_NAME.tmp.pmtiles" "$OUT_DIR/$PMTILES_NAME"

# newest edit in the coastline data: edits after it are not in this run. The editor uses it to drop
# issues that were already fixed (the run date is not enough, the planet can be days older)
data_until=$(osmium fileinfo -e -g data.timestamp.last "$work/coastline.osm.pbf" 2>/dev/null || true)
jq --argjson rc "$rc" --arg planet "${PLANET_KEY:-$PLANET_FILE}" --arg data_until "$data_until" \
  '. + {osmcoastline_rc: $rc, planet: $planet}
   + (if $data_until == "" then {} else {data_until: $data_until} end)' \
  "$work/issues-summary.json" > "$OUT_DIR/$ISSUES_NAME"
cat "$OUT_DIR/$ISSUES_NAME"
log "$PMTILES_NAME is $(du -h "$OUT_DIR/$PMTILES_NAME" | cut -f1)"

if [ -n "$AWS_S3_BUCKET" ]; then
  log "uploading to $AWS_S3_BUCKET/$S3_PREFIX/"
  aws s3 cp "$OUT_DIR/$PMTILES_NAME" "$AWS_S3_BUCKET/$S3_PREFIX/$PMTILES_NAME" \
    --acl public-read --content-type application/vnd.pmtiles
  aws s3 cp "$OUT_DIR/$ISSUES_NAME" "$AWS_S3_BUCKET/$S3_PREFIX/$ISSUES_NAME" \
    --acl public-read --content-type application/json
else
  log "AWS_S3_BUCKET is empty, files stay in $OUT_DIR"
fi

rm -rf "$work"

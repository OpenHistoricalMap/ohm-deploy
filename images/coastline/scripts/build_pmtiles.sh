#!/usr/bin/env bash
# Build coastline-ohm.pmtiles for the coastline editor and publish it.
# OHM data only, no OSM fill. It does not touch the land polygons zip, so it can
# run after build.sh in the same pod or as its own job.
#
# Layers:
#   coastlines       natural=coastline ways with dangling ends and boundary relations
#   land             osmcoastline land polygons from OHM only
#   issues           coastline issues (scripts/coastline_features.py)
#   pipeline_errors  raw osmcoastline errors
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

# Exit codes: 0 ok, 1 warnings, 2 errors (output still usable), 3 fatal
log "running osmcoastline"
rc=0
osmcoastline "$work/coastline.osm.pbf" \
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
tip -o "$work/issues.pmtiles" -l issues -Z0 -r1 \
  --no-feature-limit --no-tile-size-limit "$work/issues.geojsonseq"
tip -o "$work/pipeline_errors.pmtiles" -l pipeline_errors -Z0 -r1 \
  --no-feature-limit --no-tile-size-limit "$work/pipeline_errors.geojsonseq"

tile-join --force --no-tile-size-limit -o "$OUT_DIR/$PMTILES_NAME.tmp.pmtiles" \
  "$work/coastlines.pmtiles" "$work/land.pmtiles" "$work/issues.pmtiles" "$work/pipeline_errors.pmtiles"
mv "$OUT_DIR/$PMTILES_NAME.tmp.pmtiles" "$OUT_DIR/$PMTILES_NAME"

jq --argjson rc "$rc" --arg planet "${PLANET_KEY:-$PLANET_FILE}" \
  '. + {osmcoastline_rc: $rc, planet: $planet}' "$work/issues-summary.json" > "$OUT_DIR/$ISSUES_NAME"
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

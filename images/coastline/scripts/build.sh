#!/usr/bin/env bash
# Build land-polygons-split-3857.zip from the OHM coastlines and publish it.
# Same format as https://osmdata.openstreetmap.de/download/land-polygons-split-3857.zip,
# so the tiler loads it the same way. Also publishes the osmcoastline errors as GeoJSON
# and the land that changed over time ($DATED_NAME, for the OHM time slider).
#
# Steps: planet -> natural=coastline ways -> osmcoastline -> OSM fill -> checks -> zip -> S3
set -euo pipefail
source "$(dirname "$0")/common.sh"

mkdir -p "$DATA_DIR" "$OUT_DIR"
work=$DATA_DIR/work
rm -rf "$work" && mkdir -p "$work"

if [ -n "${PLANET_URL:-}" ]; then
  log "downloading $PLANET_URL"
  curl -fsSL -A "$USER_AGENT" -o "$PLANET_FILE" "$PLANET_URL"
  PLANET_KEY=$PLANET_URL
elif [ "${SKIP_PLANET_DOWNLOAD:-false}" != "true" ] || [ ! -f "$PLANET_FILE" ]; then
  download_planet
fi

log "filtering natural=coastline"
osmium tags-filter "$PLANET_FILE" w/natural=coastline -o "$work/coastline.osm.pbf" --overwrite
# the land that changed over time needs every coastline, so before the coast of today
log "building the land that changed over time (dated_coastlines.py bubbles)"
python3 -I "$APP_DIR/scripts/dated_coastlines.py" bubbles "$work/coastline.osm.pbf" \
  "$work/land_dated.geojsonseq" "$work/bubble_issues.geojsonseq"
land_dated=$(wc -l < "$work/land_dated.geojsonseq" | tr -d ' ')
gzip -c "$work/land_dated.geojsonseq" > "$OUT_DIR/$DATED_NAME.tmp"
mv "$OUT_DIR/$DATED_NAME.tmp" "$OUT_DIR/$DATED_NAME"
log "keeping the coastlines of today (dated_coastlines.py)"
current_coastlines "$work/coastline.osm.pbf" "$work/coastline-current.osm.pbf"
mv "$work/coastline-current.osm.pbf" "$work/coastline.osm.pbf"

# Exit codes: 0 ok, 1 warnings, 2 errors (output still usable), 3 fatal
log "running osmcoastline"
rc=0
osmcoastline "$work/coastline.osm.pbf" \
  --output-database="$work/coastline.db" \
  --output-polygons=land \
  --srs=3857 \
  --max-points="$MAX_POINTS" \
  --overwrite \
  --verbose || rc=$?
[ "$rc" -le 2 ] || { log "osmcoastline failed with rc=$rc"; exit 1; }
log "osmcoastline rc=$rc"

count=$(layer_count "$work/coastline.db" land_polygons)
error_points=$(layer_count "$work/coastline.db" error_points)
error_lines=$(layer_count "$work/coastline.db" error_lines)
log "land_polygons=$count error_points=$error_points error_lines=$error_lines"

if [ "${count:-0}" -lt "$MIN_LAND_POLYGONS" ]; then
  log "only ${count:-0} land polygons, minimum is $MIN_LAND_POLYGONS"
  exit 1
fi

# A broken coastline makes the sea flood the land, so do not publish a big drop
# Read the last json from the bucket when we have one, the staging bucket has no public URL
if [ -n "$AWS_S3_BUCKET" ]; then
  prev_json=$(aws s3 cp "$AWS_S3_BUCKET/$S3_PREFIX/$META_NAME" - 2>/dev/null || true)
else
  prev_json=$(curl -fsS -A "$USER_AGENT" "$PUBLIC_URL/$META_NAME" 2>/dev/null || true)
fi
prev=$(echo "$prev_json" | jq -r '.land_polygons // empty' 2>/dev/null || true)
log "last published land polygons: ${prev:-none}"
if [ -n "$prev" ] && [ "${FORCE:-false}" != "true" ]; then
  min=$(( prev * (100 - MAX_DROP_PCT) / 100 ))
  if [ "$count" -lt "$min" ]; then
    log "land polygons dropped from $prev to $count (more than $MAX_DROP_PCT%), not publishing. Set FORCE=true to publish anyway."
    exit 1
  fi
fi

land_db=$work/coastline.db
total=$count
if [ "$OSM_FILL" = "true" ]; then
  "$APP_DIR/scripts/merge_osm.sh" "$work/coastline.db" "$work/merged.gpkg"
  land_db=$work/merged.gpkg
  total=$(layer_count "$land_db" land_polygons)
  log "land polygons: ohm=$count total with OSM fill=$total"
fi

log "writing $ZIP_NAME"
shp_dir=$work/land-polygons-split-3857
mkdir -p "$shp_dir"
# The .shp name becomes the table name in the tiler DB
ogr2ogr -f "ESRI Shapefile" "$shp_dir/land_polygons.shp" "$land_db" land_polygons
(cd "$work" && zip -qr "$OUT_DIR/$ZIP_NAME.tmp" land-polygons-split-3857)
mv "$OUT_DIR/$ZIP_NAME.tmp" "$OUT_DIR/$ZIP_NAME"

log "writing $ERRORS_NAME"
errors_dir=$work/coastline-errors
mkdir -p "$errors_dir"
for layer in error_points error_lines; do
  ogr2ogr -f GeoJSON -t_srs EPSG:4326 "$errors_dir/$layer.geojson" "$work/coastline.db" "$layer"
done
(cd "$work" && zip -qr "$OUT_DIR/$ERRORS_NAME.tmp" coastline-errors)
mv "$OUT_DIR/$ERRORS_NAME.tmp" "$OUT_DIR/$ERRORS_NAME"

jq -n \
  --arg created "$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
  --arg planet "${PLANET_KEY:-$PLANET_FILE}" \
  --argjson rc "$rc" \
  --argjson land "$count" \
  --argjson total "$total" \
  --argjson osm_fill "$([ "$OSM_FILL" = "true" ] && echo true || echo false)" \
  --argjson points "${error_points:-0}" \
  --argjson lines "${error_lines:-0}" \
  --argjson dated "${land_dated:-0}" \
  '{created: $created, planet: $planet, osmcoastline_rc: $rc,
    land_polygons: $land, osm_fill: $osm_fill, total_polygons: $total,
    error_points: $points, error_lines: $lines, land_dated: $dated}' > "$OUT_DIR/$META_NAME"
cat "$OUT_DIR/$META_NAME"

if [ -n "$AWS_S3_BUCKET" ]; then
  for f in "$ZIP_NAME" "$ERRORS_NAME" "$DATED_NAME" "$META_NAME"; do
    log "uploading $f to $AWS_S3_BUCKET/$S3_PREFIX/"
    aws s3 cp "$OUT_DIR/$f" "$AWS_S3_BUCKET/$S3_PREFIX/$f" --acl public-read
  done
else
  log "AWS_S3_BUCKET is empty, files stay in $OUT_DIR"
fi

rm -rf "$work"

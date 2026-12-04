# coastline

Builds the land polygons for the map from the OHM coastlines. Issue OpenHistoricalMap/issues#339.

How it works:

1. Download the OHM planet and keep the `natural=coastline` ways. With `DATED_LAND=true`, keep only the coastlines of today (see Dated coastlines below).
2. Run [osmcoastline](https://osmcode.org/osmcoastline/) to make land polygons. Only closed rings make land.
3. Fill the missing land with the [osmdata](https://osmdata.openstreetmap.de/data/land-polygons.html) polygons. OHM land always wins. OSM fills only where OHM has no land yet. Turn off with `OSM_FILL=false`.
4. Upload to `$AWS_S3_BUCKET/coastline/`:
   - `land-polygons-split-3857.zip` the land polygons
   - `coastline-errors.zip` gaps and errors in the OHM coastlines, to fix in the editor
   - `land-polygons-split-3857.json` counts of the run
5. With `LOAD_TILER_DB=true`, load the zip into `land_polygons` in the tiler DB.

The run stops without publishing if the OHM land drops more than `MAX_DROP_PCT` (default 20%) from the last run. `FORCE=true` skips this check.

## Coastline PMTiles for the editor

`scripts/build_pmtiles.sh` builds `coastline-ohm.pmtiles` and `coastline-issues.json` for the coastline editor and uploads them to `$AWS_S3_BUCKET/$S3_PREFIX/`. OHM data only, no OSM fill. It runs on its own and does not change the land polygons zip. It reuses `$PLANET_FILE` when it is there.

Layers:
- `land_dated`: land that changed, one polygon between an old and a new coast. `kind` `gained` (land since `start_date`) or `lost` (land until `end_date`), `new_way_ids`, `old_way_ids`, `area_km2`.
- `coastlines`: `natural=coastline` ways with `way_id`, `version`, `first_node`, `last_node`, `closed`, `dangling_start`, `dangling_end`, `rel_ids`, `admin_levels`, `rel_count`, `start_date`, `end_date`. From zoom `COASTLINES_MIN_ZOOM` (default 4).
- `land`: osmcoastline land polygons from OHM only.
- `issues`: from `scripts/coastline_features.py`. Types: `gap`, `dangling_end`, `reversed_neighbour`, `duplicate`, `overlap`, `overlap_dated`, `clockwise_ring`, `self_intersection`, `tiny_way`, `pipeline_fix`. `priority` 1 (fix first) to 4. Dates are only used to tell versions of different eras from real errors.
- `pipeline_errors`: raw osmcoastline errors.

## Dated coastlines

osmcoastline does not read `start_date` / `end_date`, so an old and a new coast of the same place break the land. `scripts/dated_coastlines.py` resolves the dates before and after osmcoastline, with the same rules as the coastline editor:

- A way lives from `start_date` to `end_date` (exclusive). With no `end_date`, it ends when a later way with no `end_date` leaves its first node or reaches its last node.
- A range inside another one wins for its years.
- In every year, at most one active way may leave a node and one may reach it.

Commands:
- `current`: ids of the ways active today. `build_pmtiles.sh` always gives osmcoastline only these ways; `build.sh` does it with `DATED_LAND=true`.
- `bubbles`: the `land_dated` polygons, and the `bubble_open` / `bubble_crossing` issues.
- `check`: `variant_open` issues (two active ways at one node in the same year).

Not done yet: a change inside a longer range (2008-2017 inside 1956-) makes no polygon.

Run locally and test:

```bash
docker run --rm -v $PWD/data:/data ohm-coastline /app/scripts/build_pmtiles.sh
docker run --rm -v $PWD:/src -w /src ohm-coastline python3 tests/test_coastline_features.py
docker run --rm -v $PWD:/src -w /src ohm-coastline python3 tests/test_dated_coastlines.py
```

Config: `ohmCoastline` in `values.*.template.yaml`. To use this zip in a new tiler import, set `LAND_POLYGONS_URL` in `tilerImposm.env`.

Run locally:

```bash
docker build -t ohm-coastline .
docker run --rm -v $PWD/data:/data ohm-coastline /app/scripts/build.sh
```

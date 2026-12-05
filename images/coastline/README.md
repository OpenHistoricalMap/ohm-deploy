# coastline

Makes the land of the OHM map from the OHM coastlines, and the data for the coastline editor. Issue OpenHistoricalMap/issues#339.

A coastline can change over time (a port is filled, a beach erodes). Mappers draw the old and the new coast as separate ways with `start_date` / `end_date`. osmcoastline does not read dates, so we pick the right ways before it runs.

## What it does

`scripts/run.sh` runs once a week:

1. **Land of the map** (`build.sh`)
   - Take the `natural=coastline` ways from the OHM planet.
   - Keep only the coast of today (`dated_coastlines.py current`). Loose open pieces under `MAIN_CHAIN_KM` (default 50 km) with an end that nothing can close, like a river bank, are left out: osmcoastline would close them with a straight line and make false land. Set `MAIN_CHAIN_KM=0` to keep them (for example in a small test extract, where the coast is cut).
   - osmcoastline makes the land polygons.
   - Fill the land that OHM does not have yet with OSM land (`OSM_FILL=false` turns it off).
   - Build the land that changed over time (`dated_coastlines.py bubbles`) into `land-dated.geojsonseq.gz`.
   - Upload both to S3. It stops if the land drops more than `MAX_DROP_PCT` (20%) from the last run; `FORCE=true` skips this check.
2. **Tiler** (`load.sh`, with `LOAD_TILER_DB=true`): load the zip into `land_polygons` in the tiler DB. `land-dated.geojsonseq.gz` is only published for now, it is not loaded.
3. **Editor data** (`build_pmtiles.sh`, with `BUILD_PMTILES=true`): build `coastline-ohm.pmtiles` and `coastline-issues.json`. If it fails, the land is published anyway.

## Dates

`scripts/dated_coastlines.py` uses the same rules as the coastline editor:

- A way exists from `start_date` until `end_date`.
- A way with no `end_date` ends when a newer coast leaves from the same node (or reaches the same node).
- In each year, only one coast may leave a node and only one may reach it.
- A wrong date (`1950s`, `2020` before `1990`) is ignored, and reported as `bad_date`.

Between an old and a new coast there is a "bubble": the land that was gained or lost. Each bubble becomes a polygon that the time slider paints on top of the land of today, in the years when it was different. A dated island or lake also becomes one.

## Editor PMTiles

| Layer | What it has |
|---|---|
| `coastlines` | all the coastline ways, of all dates |
| `land` | the land of today, OHM only (no OSM fill) |
| `land_dated` | what to paint on top of `land`: `fill` (`land` or `water`) from `start_date` to `end_date` (empty = always / until today), and `kind` (`gained`, `lost`, `island`, `lake`) |
| `issues` | problems to fix, with `priority` 1 (first) to 4. Gaps and open ends on a loose piece shorter than `MAIN_CHAIN_KM` (default 50 km), like a river bank, get priority 4 |
| `issue_index` | one point per issue at zoom 0, for the editor issue list |
| `pipeline_errors` | raw osmcoastline errors |

Issue types: `gap`, `dangling_end`, `reversed_neighbour`, `duplicate`, `overlap`, `overlap_dated`, `clockwise_ring`, `self_intersection`, `tiny_way`, `pipeline_fix`, and for dates `bad_date`, `variant_open` (two coasts at one node in the same year), `bubble_open` (the new coast does not come back to the old one), `bubble_crossing` (old and new coast cross with no node).

## Run and test

```bash
docker build -t ohm-coastline .
docker run --rm -v $PWD/data:/data ohm-coastline /app/scripts/build.sh
docker run --rm -v $PWD/data:/data ohm-coastline /app/scripts/build_pmtiles.sh
docker run --rm -v $PWD:/src -w /src ohm-coastline python3 tests/test_coastline_features.py
docker run --rm -v $PWD:/src -w /src ohm-coastline python3 tests/test_dated_coastlines.py
```

Config: `ohmCoastline` in `values.*.template.yaml`. To use the zip in a new tiler import, set `LAND_POLYGONS_URL` in `tilerImposm.env`.

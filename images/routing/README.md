# routing

GraphHopper with an OHM plugin that stores `start_date`/`end_date` of each way, so routes only use ways that existed on the requested date. Issues #506 and #695.

- `src/` the plugin: `OhmDate` (date conversion, same as the tiler), `OhmDateParser` (stores `ohm_start`/`ohm_end`), `OhmFerrySpeedParser` (stores `ohm_ferry_speed`), `OhmImportRegistry` (registers them).
- `test/` checks `OhmDate` against the tiler conversion. It runs in the Docker build.
- `config/` GraphHopper config and the `car`, `foot`, `horse`, `carriage` and `mixed` profiles. `mixed` is foot on land plus ferry/sea routes (#1475, #1476).

Ferries (`route=ferry`) use `ohm_ferry_speed` in all profiles except car. It is the way length divided by its `duration` tag, without GraphHopper's extra 40% for waiting time, so a 25 day crossing takes 25 days. `oneway=yes` on a ferry way blocks the other direction. A ferry way must share a node with a road or path at each port, or it is not connected to anything. GraphHopper stores at most ~2147 km per edge, so long sea ways must be split in ways under ~1800 km (with the duration split too), or their distance and time are wrong.
- `scripts/start.sh` starts the server from the current graph, or builds one first if there is none for this image version.
- `scripts/update.sh` runs from a CronJob: applies replication diffs to the planet, builds a new graph and does a rolling restart of the server.
- `web/` test page: pick A and B on the map and a date. Served from the same image.

The volume keeps the planet and the graphs:

```
/data/planet.osm.pbf
/data/graphs/<version>-<timestamp>/
/data/graphs/current -> <version>-<timestamp>
```

`<version>` is a hash of `config/`, `src/` and the GraphHopper version. A graph only loads with the same profiles and encoded values, so after a change the server builds a new graph on start.

Manifests: `ohm/templates/routing/`. Values: `ohmRouting` in `values.*.template.yaml`.

Request:

```bash
curl https://routing.ohmstaging.org/route -H 'Content-Type: application/json' -d '{
  "points": [[2.3222, 48.8366], [2.3822, 48.8766]],
  "profile": "car",
  "custom_model": {"priority": [{"if": "ohm_start > 1900.5 || ohm_end < 1900.5", "multiply_by": "0"}]}
}'
```

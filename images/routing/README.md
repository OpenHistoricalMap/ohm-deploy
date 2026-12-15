# routing

GraphHopper with an OHM plugin. Routes only use ways that existed on the requested date (#506, #695).

## Profiles

| Profile | Uses | Issue |
|---|---|---|
| `car`, `foot`, `horse`, `carriage` | roads and paths, plus ferries (except car) | #506 |
| `train` | railways only | #1474 |
| `ship` | ferries (`route=ferry`) only | #1475 |
| `mixed` | foot + ferry + train | #1476 |

## Files

- `src/` the plugin, copied into GraphHopper's `core` module by the Dockerfile:
  - `OhmDate`, `OhmDateParser`: `start_date`/`end_date` → `ohm_start`/`ohm_end`
  - `OhmFerrySpeedParser`: ferry speed → `ohm_ferry_speed`
  - `OhmRailParser`: rail access and speed → `ohm_rail_access`/`ohm_rail_speed`
  - `OhmStreetNames`: street names from `type=street` relations
  - `OhmImportRegistry`: registers them
- `test/` checks `OhmDate` against the tiler. It runs in the Docker build.
- `config/` GraphHopper config and one JSON file per profile.
- `scripts/start.sh` starts the server. If there is no graph for this image version, it builds one first.
- `scripts/update.sh` runs from a CronJob. It applies replication diffs, builds a new graph and restarts the server.
- `web/` test page: pick A, B, a profile and a date. The URL keeps them, so you can share a route.

## Street names

A way takes the name of its `type=street` (or `associatedStreet`) relations. A street can change its name, so the import adds one copy of the way for each name period, with that name and those dates. The date filter picks the right copy. When two relations cover the same date, the one that started last wins. Where no relation covers a date, the copy keeps the way's own `name`. Only the graph gets the copies, the OHM data does not change.

Dates are kept to the day: the first and last day of a way are included.

Limit: a barrier node (gate, bollard) on a copied way only blocks the first copy.

## Ferries

- Speed = way length / `duration` tag. A 25 day crossing takes 25 days.
- `oneway=yes` blocks the other direction.
- Split sea ways longer than ~1800 km, and split the `duration` too. GraphHopper stores at most ~2147 km per edge.
- The test page sends `snap_preventions: []` for `ship`, so a point can start on a ferry line.

## Railways

- GraphHopper drops railways on import. The Dockerfile patches `OSMParsers.acceptWay` to keep `rail`, `narrow_gauge`, `light_rail`, `subway`, `tram`, `monorail`, `funicular` and `preserved`.
- Speed = 70% of `maxspeed`, or a default per railway type.
- `oneway=yes` blocks the other direction.

## Connections in `mixed`

In OHM a station is a node next to the track and a ferry ends in the water, so streets, railways and ferries rarely share a node. We don't want mappers to add fake connections, so after the import `OhmTransfers` adds short walking links in the graph only:

- `railway=station`/`halt` or `public_transport=station` node: links the nearest railway and the nearest street or path, both up to 300 m away.
- `amenity=ferry_terminal` node: links the nearest ferry and the nearest street, up to 300 m.
- Open end of a ferry line (no street on it): links to the nearest street, up to 1 km.

A long edge is split at the closest point. A link takes the walking time plus 5 minutes, keeps the station's dates and is called "Transfer at <station name>". Only `mixed` uses links (`ohm_transfer`). Stations mapped as areas, or not mapped at all, get no link.

`prepare.min_network_size` is 10 (GraphHopper uses 200). With 200, the `ship` network is too small and gets removed.

`index.max_region_search` is 20 (GraphHopper uses 4), so a point snaps to ways up to ~6 km away instead of ~1.2 km. Many areas still have few ways in OHM. The value is read when the graph loads, but it is in `config/`, so changing it builds a new graph.

## Graphs

```
/data/planet.osm.pbf
/data/graphs/<version>-<timestamp>/
/data/graphs/current -> <version>-<timestamp>
```

`<version>` is a hash of `config/`, `src/` and the GraphHopper version. After a change to any of them, the server builds a new graph on start.

Manifests: `ohm/templates/routing/`. Values: `ohmRouting` in `values.*.template.yaml`.

## Request

```bash
curl https://routing.ohmstaging.org/route -H 'Content-Type: application/json' -d '{
  "points": [[2.3222, 48.8366], [2.3822, 48.8766]],
  "profile": "car",
  "custom_model": {"priority": [{"if": "ohm_start > 1900.5 || ohm_end < 1900.5", "multiply_by": "0"}]}
}'
```

# coastline

Image of the weekly coastline job: land polygons for the tiler and the data for the coastline editor. The code is in [OpenHistoricalMap/ohm-coastline-processor](https://github.com/OpenHistoricalMap/ohm-coastline-processor); see its README for what it does and how to test it.

The Dockerfile fetches the processor at `PROCESSOR_SHA` and runs its tests while it builds. To deploy a new version, set `PROCESSOR_SHA` to the processor commit and open a PR here: chartpress builds the new image.

Config: `ohmCoastline` in `values.*.template.yaml`, cron job in `ohm/templates/coastline`. To use the zip in a new tiler import, set `LAND_POLYGONS_URL` in `tilerImposm.env`.

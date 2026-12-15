# Bogota KDE maps

One 300-dpi PNG per group. There are 112 LLM maps and 13 human outputs, including each of the five Tripadvisor reviews separately. Reddit thread H001 (1xd3197) is omitted by user request. Tripadvisor H014 has a no-local-point panel; its KDE is not invented. One/two-location sources are labelled sparse/exploratory.

Weights count every occurrence, pooling the five repetitions for each LLM model/configuration/perspective. Gaussian bandwidth 500 m; cells 100 m; EPSG:32618; full Bogota boundary mask; no edge correction. The main urban window is fixed, and all mapped locations appear in the enlarged full-city inset. Best-fit and representative-point counts remain visible. Density reflects place mentions, not actual activity/population.

All LLM figures share one square-root colour scale (gamma 0.5, limits 0-30). All human figures share another (gamma 0.5, limits 0-140). Only colour mapping is transformed; KDE densities, input weights and bandwidth are unchanged. Legend ticks retain actual weighted mentions/km2. Consult the numeric legends when comparing human with LLM figures, and remember that source lengths differ. Shared scales and all settings are recorded in settings.json. The earlier reviewed-only location layer remains available for sensitivity work.

map_index.csv links file names, group IDs, exact image hashes, peaks and legend limits. group_manifest.csv retains source/configuration/perspective/repetition membership. weighted_locations.csv contains the shared reproducible input weights. summary.json records input hashes and software versions. No individual PDFs, metadata files or raster arrays are written per map. Reproduce with project_notes/generate_kde_maps.py. No model API requests or generation notebooks are involved.

Basemap roads and full municipal boundary: OpenStreetMap contributors, https://www.openstreetmap.org/copyright. Roads use the user-supplied QGIS export data/osm/bogota_roads.gpkg. Original narratives retain their source-specific rights.

# Bogotá KDE maps for the remaining LLM configurations

This extension adds 176 maps from 880 descriptions. Together with the [original series](../kde_maps/README.md), it covers all 1,440 LLM descriptions in 288 maps. Each map pools five repetitions of one configuration and perspective.

## Find the maps and their inputs

- [All 288 LLM maps](all_llm_maps.csv) lists the model, settings, perspective, document IDs, and relative PNG path for each map.
- [New map index](map_index.csv) records the peaks, scales, and PNG checksums. The new maps are in `maps/` as one 300-dpi PNG per group.
- [Geocoded mentions](geocoded_mentions.csv) records the source text offsets, spatial decision, and coordinate provenance for each candidate. [Weighted locations](weighted_locations.csv) gives the point inputs used by the KDE.
- [Geocoding review queue](geocoding_review_queue.csv) lists the remaining occurrences by place or review key, with context and document IDs.

## Spatial coverage and comparability

The offline pass mapped 16,058 mentions. It reused 16,030 existing assignments and derived 28 more from exact street names in the local OpenStreetMap road export. All mapped points fall within the Bogotá district boundary. Another 1,297 occurrences across 534 review keys remain unresolved. The other 5,313 candidates were excluded as nonspecific, outside Bogotá, or broad regional references. The new KDE surfaces use the mapped mentions, and each map reports its unresolved count.

The extension uses the original 500 m Gaussian bandwidth, 100 m grid, UTM 18N projection, boundary mask, and urban view with a full-district inset. Each contributing mention adds one unit of weight. All LLM maps share the square-root colour scale from 0 to 30 mentions per km². Two new maps peak above 30 and show the top colour at those values. Their exact peaks are in the map index.

Run `project_notes/extend_llm_kde.py` from the project root to prepare the tables, then run it with `--render` to produce the maps. The workflow uses the existing extraction audit, reviewed geocoding register, and local OSM road and boundary data. It requires zero API requests. Basemap and boundary attribution goes to [OpenStreetMap contributors](https://www.openstreetmap.org/copyright).

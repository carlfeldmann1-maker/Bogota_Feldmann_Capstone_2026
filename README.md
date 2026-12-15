# Whose City Is It? Bogotá, Colombia

Carl Feldmann · University of Vienna · Capstone Project 2026

This project compares how human sources and five language models describe Bogotá. The corpus contains 14 human narratives and 1,440 model descriptions. The model experiment covers 18 configurations and 16 perspectives, with five independent repetitions per configuration and perspective.

Release snapshot: 15 December 2026. Project contact: [Carl Feldmann on GitHub](https://github.com/carlfeldmann1-maker).

## Results

| Analysis | Start here | Data behind the figures |
|---|---|---|
| Spatial signature | [Index of 288 LLM KDE maps](outputs/kde_llm_extension/all_llm_maps.csv) · [13 human maps](outputs/kde_maps) | [Original point weights](outputs/kde_maps/weighted_locations.csv) · [Additional point weights](outputs/kde_llm_extension/weighted_locations.csv) · [Unresolved geocodes](outputs/kde_llm_extension/geocoding_review_queue.csv) |
| Semantic signature | [Place and entity Jaccard figures](outputs/semantic_signature_complete/jaccard) · [Text cosine heatmaps](outputs/semantic_embeddings) | [Normalized document sets](outputs/semantic_signature_complete/document_sets.json) · [Embedding manifest](outputs/semantic_embeddings/document_manifest.csv) |
| AI–human alignment | [Alignment figures](outputs/human_alignment) · [Combined cell means](outputs/human_alignment/alignment_cells_combined.csv) | [Jaccard pairs](outputs/human_alignment/jaccard_pairs.csv) · [Cosine pairs](outputs/human_alignment/cosine_pairs.csv) |

## Repository layout

- [Data](data/) contains the human source register, Wikimedia text extracts, and the Bogotá OpenStreetMap roads.
- [Notebooks](notebook/) contains the generation, preparation, extraction and mapping notebooks used for the retained stages. [Production scripts](project_notes/) include the prompts, normalization, geocoding and similarity code.
- [Outputs](outputs/) contains the [LLM workbook](outputs/city_llm_generated_descriptions_final.xlsx), stage datasets, numeric result tables, and figures. The stage folders preserve workflow paths.
- [Data dictionary](docs/DATA_DICTIONARY.md) explains the identifiers, scores, spatial settings, and source access.

## From descriptions to results

1. **Collect the corpus.** The human narratives come from travel guides, reference articles, news, Reddit, and Tripadvisor. The collection notebooks generated the LLM descriptions from a shared prompt design across 16 perspectives. See the [human source register](data/human_sources.csv) and [LLM model settings by description](outputs/semantic_embeddings/document_manifest.csv).
2. **Prepare the text and extract names.** Quality review and text cleaning preceded analysis. Spanish human narratives were translated to English, and LaTeX-like formatting was converted where present. The workflow extracted geographic and other named entities, recorded their source spans and occurrence counts, and normalized aliases. See the [text-processing log](outputs/analysis_preparation/text_processing_log.csv) and [normalization audit](outputs/semantic_signature_complete/normalization_audit.csv).
3. **Build the spatial signature.** Geocoded names were checked against the Bogotá boundary and assigned representative points where needed. Each LLM map pools five repetitions of one configuration and perspective. KDE uses mention frequencies, a 500 m bandwidth, and a 100 m grid. The [map index](outputs/kde_llm_extension/all_llm_maps.csv) records the source descriptions, and the [review queue](outputs/kde_llm_extension/geocoding_review_queue.csv) lists unresolved geocodes excluded from the density estimates.
4. **Build the semantic and alignment results.** Jaccard compares normalized place and named-entity sets. Cosine compares text embeddings from `text-embedding-3-large`. Four long human narratives use word-count-weighted averages of chunk vectors, normalized after averaging. The [data dictionary](docs/DATA_DICTIONARY.md) explains the score units and grouping.

## Reproduce the figures

Create a Python environment, install `requirements.txt`, and run these commands from the repository root. They use the saved point tables, entity sets, and embeddings.

```sh
python -m pip install -r requirements.txt
python project_notes/generate_kde_maps.py --group LLM_113
python project_notes/build_jaccard_analysis.py --full
python project_notes/semantic_text_embeddings.py analyse
python project_notes/build_human_alignment_jaccard.py
python project_notes/build_human_alignment_cosine.py
```

Omit `--group LLM_113` to rebuild the complete map collection under `rebuilt_maps/`. The similarity commands regenerate their result folders in place. The code used for earlier collection and review stages is supplied as provenance. Running those stages end to end requires access to the working human corpus and, for selected stages, external services and earlier review inputs.

The generation notebooks use `CLIENT_ID` and `CLIENT_SECRET` from the process environment. The embedding collection code uses `OPENAI_API_KEY` with `text-embedding-3-large`. The figure commands above work offline.

## Data access and attribution

The [source register](data/human_sources.csv) identifies all 14 human narratives. The repository includes their derived names, embeddings and similarity results. The [Wikipedia and Wikivoyage extracts](data/human_open/ATTRIBUTION.md) include source-specific Creative Commons notices. For the other sources, use the URLs in the register to locate the original material.

The Bogotá boundary and road basemap come from [OpenStreetMap contributors](https://www.openstreetmap.org/copyright). The road layer and cached basemap are OpenStreetMap-derived data under the ODbL. [Boundary provenance](outputs/geocoding/boundary_provenance.json) records the source used by the project.

Carl Feldmann’s original contributions are available under the [CC0 1.0 public-domain dedication](LICENSE.md). The Wikimedia and OpenStreetMap notices apply to their respective material.

## Related documentation

- [Data dictionary](docs/DATA_DICTIONARY.md) and [release notes](docs/RELEASE_REVIEW.md).
- General reproducibility references from the course. [The Turing Way](https://book.the-turing-way.org/) · [Kitzes, The Basic Reproducible Workflow Template](https://doi.org/10.1525/j.ctv1wxsc7.7)

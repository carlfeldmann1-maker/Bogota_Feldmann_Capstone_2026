# Data dictionary

| Field | Meaning |
|---|---|
| `doc_id` | Stable description identifier. Human narratives use `H001`–`H014`; generated descriptions use `L_` identifiers. |
| `model_or_source`, `temperature`, `reasoning`, `perspective`, `repetition` | Experiment settings and repetition. Each LLM configuration–perspective group has five repetitions. |
| `input_sha256`, `analysis_text_sha256` | Text fingerprints used to join results and check provenance. The two hashes can differ where the input was converted to plain text. |
| `raw_mention`, `start`, `end` | Source wording and zero-based, end-exclusive character span in the stage's input text. |
| `canonical_id`, `canonical_name` | Normalized identity and display label. Alias and contextual decisions are retained in the normalization audit. |
| `mapping_included`, `latitude`, `longitude` | Spatial inclusion and representative point in WGS 84. Points can represent point features, lines, or areas. |
| `group_id` | Map identifier. The group manifests retain the description IDs behind each map. |
| `mention_count` | Number of occurrences at a location or in a document. KDE uses occurrence weights. |

## Analysis

Human text was translated to English before extraction where needed. LaTeX-like formatting was converted to plain text where found in the generated descriptions. Place and other named-entity results preserve individual occurrences and separate normalized sets for similarity calculations.

The maps use a Gaussian KDE with a 500 m bandwidth and a 100 m projected grid in UTM zone 18N. The full Bogotá boundary clips the surface. The original LLM set contains 112 maps and the extension adds 176. Each LLM map combines five repetitions. Human maps use one narrative per source or forum thread, with separate maps for each Tripadvisor review. One Reddit thread had no place names and was omitted. The additional LLM series has 1,297 unresolved occurrences across 534 review keys. Those occurrences do not contribute density.

The Jaccard score divides the number of shared normalized names by the number of distinct names in either set. Two empty sets have undefined similarity. Cosine similarity uses `text-embedding-3-large` vectors. Four long human narratives use normalized, word-count-weighted aggregates of chunk vectors. The AI–human cell tables average the five comparisons against each human source. Both measures describe similarity under their respective text representations.

Human source context and paths to private text are blank in the released copies of applicable tables. Counts, IDs and scores are retained. The working audit hashes refer to the original analysis inputs. Two openly licensed source extracts are available with their [attribution notices](../data/human_open/ATTRIBUTION.md).

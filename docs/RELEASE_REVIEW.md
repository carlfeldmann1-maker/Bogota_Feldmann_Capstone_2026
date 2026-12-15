# Release review

- Confirm the course reviewers can open the private repository before submitting its URL.
- Review the human source register, derived data, and the Wikipedia and Wikivoyage extracts with their attribution notices. The local review folder `data/human/` contains all 14 original extracts and the two English translations. Git ignores that folder.
- Confirm the Wikitravel contributor attribution before publishing its extract. For the other non-Wikimedia originals, establish the applicable reuse permission or exception before sharing complete texts through GitHub.
- Review the included map and heatmap figures and their CSV inputs. The GeoPackage is the largest single input. The repository includes one PNG per KDE map.
- Review the OpenStreetMap attribution and any requirements that apply to sharing the derived geographic layers.
- Review the contents of the existing `main` branch before combining the release with it.

The release excludes pilot notebooks and pilot results, tutor notebooks, credentials, API attempt logs, archived human pages, older result bundles, presentation drafts, and the local Python environment.

## Human text reuse

- The Wikipedia and Wikivoyage extracts have source and contributor links and the applicable Creative Commons notices. [Wikimedia reuse terms](https://foundation.wikimedia.org/wiki/Policy:Terms_of_Use)
- Wikitravel text is generally reusable under CC BY-SA 3.0. The Bogotá contributor credit needs to be verified for the saved extract. [Wikitravel reuse guide](https://wikitravel.org/wiki/shared/index.php?title=How_to_re-use_Wikitravel_guides)
- The other extracts have no confirmed reuse permission for an upload. Reddit users retain their rights, and the Tripadvisor, Colombia Travel, and Wendy Perrin terms restrict copying or redistribution. [Reddit User Agreement](https://redditinc.com/policies/user-agreement) · [Tripadvisor terms](https://tripadvisor.mediaroom.com/us-terms-of-use) · [Colombia Travel terms](https://colombia.travel/en/general-terms-and-conditions-use-website) · [Wendy Perrin terms](https://www.wendyperrin.com/terms-of-use/)
- If the course requires complete copies, confirm the approved submission channel with the tutor. Austria’s teaching exception has conditions concerning the institution, purpose and access. [Austrian Copyright Act, section 42g](https://www.ris.bka.gv.at/NormDokument.wxe?Abfrage=Bundesnormen&Anlage=&Artikel=&FassungVom=2026-02-27&Gesetzesnummer=10001848&Paragraf=42g&Uebergangsrecht=)

## Local review copy

The folder contains 5,598 files and occupies 614 MiB. The file count includes Git-ignored human texts. The credential scan found no matches in the reviewed files.

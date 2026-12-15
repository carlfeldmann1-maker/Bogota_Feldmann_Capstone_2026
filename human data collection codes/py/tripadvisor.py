"""Extract individual reviews from the locally saved Tripadvisor HTML."""

from datetime import datetime
import json
from pathlib import Path
import re

from bs4 import BeautifulSoup


DATA_FOLDER = Path(__file__).resolve().parents[2] / "data" / "human"
INPUT_FILE = DATA_FOLDER / "Tripadvisor.html"
OUTPUT_FOLDER = DATA_FOLDER / "tripadvisor_reviews"
JSON_FILE = DATA_FOLDER / "bogota_tripadvisor_reviews.json"


def clean_text(text):
    """Normalize whitespace without rewriting review content."""
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def extract_reviews(html):
    # This older saved page has unbalanced div tags. Split at the original
    # review boundaries first so metadata and prose cannot cross into a neighbor.
    boundary = re.compile(
        r'''<div\b(?=[^>]*\bclass\s*=\s*["'][^"']*\breviewSelector\b)[^>]*>''',
        re.IGNORECASE,
    )
    starts = list(boundary.finditer(html))
    if not starts:
        raise RuntimeError("No review blocks found in the saved Tripadvisor HTML.")

    reviews = []
    seen = set()
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(html)
        soup = BeautifulSoup(html[match.start():end], "html.parser")
        block = soup.select_one(".reviewSelector")
        identifier = re.fullmatch(r"review_(\d+)", block.get("id", ""))
        if not identifier:
            raise RuntimeError(f"Missing review ID in block {index + 1}.")
        review_id = identifier.group(1)
        if review_id in seen:
            raise RuntimeError(f"Duplicate review ID: {review_id}")
        seen.add(review_id)

        paragraphs = soup.select(f".entry p[id='review_{review_id}']")
        if not paragraphs:
            raise RuntimeError(f"No review body found for {review_id}.")
        parts = []
        for paragraph in paragraphs:
            for tag in paragraph(["script", "style", "img"]):
                tag.decompose()
            for br in paragraph.find_all("br"):
                br.replace_with("\n")
            parts.append(clean_text(paragraph.get_text()))
        text = "\n\n".join(part for part in parts if part)
        if not text:
            raise RuntimeError(f"Empty review body for {review_id}.")

        def field(selector):
            node = soup.select_one(selector)
            return clean_text(node.get_text(" ", strip=True)) if node else None

        displayed_date = field(".ratingDate")
        review_date = None
        if displayed_date:
            review_date = datetime.strptime(
                re.sub(r"^Reviewed\s+", "", displayed_date), "%B %d, %Y"
            ).date().isoformat()
        rating = soup.select_one(".ui_bubble_rating")
        rating_match = re.search(r"\bbubble_(\d+)\b", " ".join(rating.get("class", []))) if rating else None

        reviews.append({
            "review_id": review_id,
            "city": "Bogotá, Colombia",
            "source_type": "Tripadvisor",
            "source_url": f"https://www.tripadvisor.com/ShowUserReviews-g294074-r{review_id}-Bogota.html",
            "source_url_method": "Individual-review URL constructed from the review ID in the saved HTML; not checked online.",
            "source_file": "data/human/Tripadvisor.html",
            "title": (field(".quote") or "").strip("“”"),
            "author": field(".username"),
            "author_location": field(".member_info .location"),
            "review_date": review_date,
            "review_date_displayed": displayed_date,
            "rating_out_of_5": int(rating_match.group(1)) / 10 if rating_match else None,
            "language": "English",
            "description": text,
            "word_count": len(text.split()),
            "text_file": f"data/human/tripadvisor_reviews/review_{review_id}.txt",
            "collection_method": "Extracted from manually saved HTML; review prose isolated and whitespace normalized. Review date is the publication date, not the collection date.",
        })
    return reviews


def main():
    # Validate every review before writing any output.
    reviews = extract_reviews(INPUT_FILE.read_text(encoding="utf-8-sig"))
    OUTPUT_FOLDER.mkdir(parents=True, exist_ok=True)
    for review in reviews:
        (OUTPUT_FOLDER / f"review_{review['review_id']}.txt").write_text(
            review["description"] + "\n", encoding="utf-8"
        )
    JSON_FILE.write_text(json.dumps(reviews, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Extracted {len(reviews)} separate reviews to: {OUTPUT_FOLDER}")
    print(f"Structured review records: {JSON_FILE}")
    for review in reviews:
        print(f"{review['review_id']}: {review['author']} | {review['review_date']} | {review['word_count']} words")


if __name__ == "__main__":
    main()

"""Clean the locally saved Wendy Perrin guide to Bogota."""

from pathlib import Path
import re

from bs4 import BeautifulSoup
import trafilatura


DATA_FOLDER = Path(__file__).resolve().parents[2] / "data" / "human"
INPUT_FILE = DATA_FOLDER / "Bogotá, Colombia_ Insider's Guide - Wendy Perrin.html"
OUTPUT_FILE = DATA_FOLDER / "bogota_wendy_perrin.txt"


def normalize_text(text):
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    return re.sub(r"\n{3,}", "\n\n", text).strip()


def clean_travel_blog(html):
    text = trafilatura.extract(
        html,
        include_links=False,
        include_images=False,
        include_tables=False,
        include_comments=False,
        favor_precision=True,
    )
    if not text or not text.strip():
        raise RuntimeError("No article text found in the saved travel blog HTML.")
    text = normalize_text(text)

    # The extractor keeps the practical-advice paragraphs but omits their
    # headings. Restore those labels from the saved HTML without changing prose.
    soup = BeautifulSoup(html, "html.parser")
    for section in soup.select(".travel-tip-item-content.advice-item"):
        heading = section.find("h3")
        paragraph = section.select_one(".insider-advice p")
        if heading is None or paragraph is None:
            continue
        label = heading.get_text(" ", strip=True)
        anchor = normalize_text(paragraph.get_text("", strip=False))
        if anchor and anchor in text and label not in text.splitlines():
            text = text.replace(anchor, label + "\n" + anchor, 1)
    return text


def main():
    text = clean_travel_blog(INPUT_FILE.read_text(encoding="utf-8-sig"))
    OUTPUT_FILE.write_text(text + "\n", encoding="utf-8")
    print(f"Saved to: {OUTPUT_FILE}")
    print(f"Characters: {len(text):,}")
    print(f"Words: {len(text.split()):,}")


if __name__ == "__main__":
    main()

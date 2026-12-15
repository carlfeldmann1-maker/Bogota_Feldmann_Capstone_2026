"""Clean Wikitravel article text copied manually from the browser."""

from pathlib import Path
import re


def clean_text(text):
    """Normalize whitespace while preserving the article's wording."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def main():
    # Resolve paths from this script so it also works from other directories.
    assignment_folder = Path(__file__).resolve().parents[2]
    data_folder = assignment_folder / "data" / "human"
    input_file = data_folder / "bogota_wikitravel_raw.txt"
    output_file = data_folder / "bogota_wikitravel.txt"

    raw_text = input_file.read_text(encoding="utf-8-sig")
    text = clean_text(raw_text)
    if not text:
        raise RuntimeError(f"No article text found in: {input_file}")

    # Keep the raw file intact and save the cleaned version separately.
    output_file.write_text(text + "\n", encoding="utf-8")
    print(f"Saved cleaned text to: {output_file}")
    print(f"Characters: {len(text):,}")


if __name__ == "__main__":
    main()

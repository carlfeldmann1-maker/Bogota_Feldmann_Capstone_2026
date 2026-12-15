"""Extract the Reuters article from the locally saved HTML page."""

from pathlib import Path
import re

import trafilatura


DATA_FOLDER = Path(__file__).resolve().parents[2] / "data" / "human"
INPUT_FILE = DATA_FOLDER / "Bogotá like a local _ Reuters.html"
OUTPUT_FILE = DATA_FOLDER / "reuters.txt"


def clean_reuters_html(html):
    """Extract article prose using the same settings as the Britannica script."""
    text = trafilatura.extract(
        html,
        include_links=False,
        include_images=False,
        include_tables=False,
        include_comments=False,
        favor_precision=True,
    )
    if not text or not text.strip():
        raise RuntimeError("No article text found in the saved Reuters HTML.")

    # This saved page's extraction includes these non-article footer lines.
    # Remove them only from the end; retain all article prose and DATA POINTS.
    lines = text.splitlines()
    while lines:
        last_line = lines[-1].strip()
        if (
            not last_line
            or last_line == "Sign up here."
            or last_line.startswith("Editing by ")
            or last_line == "Our Standards: The Thomson Reuters Trust Principles."
        ):
            lines.pop()
        else:
            break

    text = "\n".join(lines).replace("\u00a0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text).strip()
    if not text:
        raise RuntimeError("No article text remained after cleaning.")
    return text


def main():
    html = INPUT_FILE.read_text(encoding="utf-8-sig")
    text = clean_reuters_html(html)
    OUTPUT_FILE.write_text(text + "\n", encoding="utf-8")
    print(f"Saved to: {OUTPUT_FILE}")
    print(f"Characters: {len(text):,}")
    print(f"Words: {len(text.split()):,}")


if __name__ == "__main__":
    main()

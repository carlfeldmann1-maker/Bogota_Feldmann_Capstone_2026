import requests
import trafilatura
from pathlib import Path
import re


URL = "https://www.britannica.com/place/Bogota"
OUTPUT_FILE = (
    Path(__file__).resolve().parents[2] / "data" / "human" / "bogota_britannica.txt"
)
RAW_FILE = OUTPUT_FILE.with_name("britannica_bogota_raw.txt")


def clean_manual_britannica_text(raw_text):
    """Approximate article-only HTML extraction for this manually copied page.

    These boundaries and exclusions were checked against the Bogota raw copy.
    They are specific to that copy, not a general plain-text article detector.
    """
    start = raw_text.find("Bogotá, capital of Colombia.")
    end = raw_text.find("The Editors of Encyclopaedia Britannica", start)
    if start < 0 or end < 0:
        raise RuntimeError("Could not identify the Bogota article boundaries in the raw file.")

    # Exclude image descriptions/captions, a quiz, and a subscription promotion.
    excluded_prefixes = (
        "People walk and gather in front of",
        "Metropolitan Cathedral Basilica of BogotáPeople",
        "Statue of Simón Bolívar in Plaza de Bolívar, Bogotá",
        "Pakistan Monument is a landmark in Islamabad",
        "Britannica Quiz",
        "Countries and Capitals Quiz",
        "Wide view of a main road in Bogota",
        "Roadway in urban Bogotá, Colombia",
        "Explore Britannica Premium!",
        "The trusted destination for professionals, college students, and lifelong learners.",
        "Penguin, ship, mountain, atlasshohei ohtani",
        "El Campín Stadium in Bogotá, Colombia",
    )
    lines = []
    for line in raw_text[start:end].splitlines():
        line = re.sub(r"[ \t\u00a0]+", " ", line).strip()
        if not line.startswith(excluded_prefixes):
            lines.append(line)
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    if not text:
        raise RuntimeError("No article text remained after cleaning.")
    return text


def get_britannica_text(url):
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/131.0 Safari/537.36"
        )
    }

    response = requests.get(
        url,
        headers=headers,
        timeout=30
    )

    if response.status_code == 403:
        raise RuntimeError(
            "Britannica blocked the automated request (HTTP 403). "
            "Open https://www.britannica.com/place/Bogota in your browser "
            "and collect the accessible article text manually."
        )
    response.raise_for_status()

    text = trafilatura.extract(
        response.text,
        include_links=False,
        include_images=False,
        include_tables=False,
        include_comments=False,
        favor_precision=True
    )

    if not text:
        raise RuntimeError(
            "Could not extract article text. "
            "The website may have blocked the request or changed its structure."
        )

    return text


def main():
    if RAW_FILE.exists():
        text = clean_manual_britannica_text(RAW_FILE.read_text(encoding="utf-8-sig"))
        print(f"Cleaned manual copy: {RAW_FILE}")
    else:
        text = get_britannica_text(URL)

    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_FILE.write_text(text + "\n", encoding="utf-8")
    print(f"Saved to: {OUTPUT_FILE}")
    print(f"Characters: {len(text):,}")


if __name__ == "__main__":
    main()

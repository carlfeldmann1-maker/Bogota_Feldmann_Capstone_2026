import requests
import re


def get_wikipedia_plain_text(page_title):
    """
    Download the plain-text content of a Wikipedia article.
    """

    api_url = "https://en.wikipedia.org/w/api.php"

    params = {
        "action": "query",
        "prop": "extracts",
        "titles": page_title,
        "redirects": 1,
        "explaintext": 1,
        "exsectionformat": "plain",
        "format": "json",
        "formatversion": 2,
    }

    headers = {
        "User-Agent": "MyWikipediaDownloader/1.0 (your-email@example.com)"
    }

    response = requests.get(
        api_url,
        params=params,
        headers=headers,
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    pages = data["query"]["pages"]

    if not pages:
        raise RuntimeError(f"Page not found: {page_title}")

    page = pages[0]

    if "missing" in page:
        raise RuntimeError(f"Wikipedia page does not exist: {page_title}")

    text = page.get("extract", "")

    # Clean excessive whitespace
    text = re.sub(r"[ \t]+", " ", text)

    # Remove excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)

    text = text.strip()
    if not text:
        raise RuntimeError(f"Wikipedia returned no article text for: {page_title}")

    return text


# --------------------------------------------------
# Download Bogota (Wikipedia resolves the redirect to Bogotá)
# --------------------------------------------------

page = "Bogota"

text = get_wikipedia_plain_text(page)

# Save as UTF-8 text
output_file = "data/human/bogota_wikipedia.txt"

with open(output_file, "w", encoding="utf-8") as f:
    f.write(text)

print(f"Saved: {output_file}")
print(f"Characters: {len(text):,}")

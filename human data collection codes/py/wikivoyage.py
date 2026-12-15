import requests
from bs4 import BeautifulSoup
import re


def get_wikivoyage_article(page_title):
    """
    Download and clean an English Wikivoyage article.
    """

    api_url = "https://en.wikivoyage.org/w/api.php"

    params = {
        "action": "parse",
        "page": page_title,
        "prop": "text",
        "format": "json",
    }

    headers = {
        "User-Agent": "MyTravelResearchBot/1.0 (your-email@example.com)"
    }

    response = requests.get(
        api_url,
        params=params,
        headers=headers,
        timeout=30
    )

    response.raise_for_status()

    data = response.json()

    if "error" in data:
        raise RuntimeError(data["error"])

    html = data["parse"]["text"]["*"]

    soup = BeautifulSoup(html, "html.parser")

    # Remove things that aren't useful in a plain-text copy
    for tag in soup([
        "script",
        "style",
        "noscript",
        "table",
        "img",
        "figure",
        "sup"
    ]):
        tag.decompose()

    # Add spacing around headings
    for heading in soup.find_all(["h1", "h2", "h3", "h4", "h5"]):
        heading.insert_before("\n\n")
        heading.insert_after("\n")

    # Convert links to their visible text
    for link in soup.find_all("a"):
        link.replace_with(link.get_text(" ", strip=True))

    # Extract text
    text = soup.get_text("\n")

    # Normalize whitespace
    text = re.sub(r"[ \t]+", " ", text)

    # Remove spaces surrounding newlines
    text = re.sub(r" *\n *", "\n", text)

    # Collapse excessive blank lines
    text = re.sub(r"\n{3,}", "\n\n", text)

    return text.strip()


# --------------------------------------------------
# Download Vienna
# --------------------------------------------------

page = "Bogotá"

text = get_wikivoyage_article(page)

# Save as UTF-8 text
output_file = "data/human/bogota_wikivoyage.txt"

with open(output_file, "w", encoding="utf-8") as f:
    f.write(text)

print(f"Saved to: {output_file}")
print(f"Characters: {len(text):,}")
"""Record direct HTML/PDF access without conflating failed access and HTML receipt."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import urllib.error
import urllib.request
from urllib.parse import urldefrag

from build import ROOT, read, encode


def fetch(url):
    row = {"url": url, "checked_utc": datetime.now(timezone.utc).isoformat()}
    try:
        request = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0", "Accept-Encoding": "identity"})
        with urllib.request.urlopen(request, timeout=16) as response:
            body = response.read()
            row.update(http=response.status, effective_url=response.url, bytes=len(body),
                       mime=response.headers.get_content_type(), content_sha256=hashlib.sha256(body).hexdigest())
    except (OSError, ValueError) as error:
        row["direct_access_failure"] = type(error).__name__
        if isinstance(error, urllib.error.HTTPError):
            row["http"] = error.code
    return row


def main():
    cards = read(ROOT / "demo/docs/data.json")["cards"]
    urls = sorted({urldefrag(citation["url"])[0] for card in cards if "-" in card["id"] and int(card["id"].split("-")[1]) >= 5
                   for citation in card["citations"]})
    with ThreadPoolExecutor(max_workers=8) as pool:
        result = list(pool.map(fetch, urls))
    (ROOT / "source_notes/source-receipts.json").write_bytes(encode(result))
    print(json.dumps({"direct_http_200": sum(row.get("http") == 200 for row in result), "total": len(result)}))


if __name__ == "__main__":
    main()

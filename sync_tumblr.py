import json
import os
import re
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import pytumblr
import requests
from bs4 import BeautifulSoup

FEED_URL = "https://nomadutilities.com/feed.xml"
POSTED_FILE = "posted_tumblr.json"
POST_STATE = "draft"  # Switch to "published" after checking your first draft!


def load_posted():
    if os.path.exists(POSTED_FILE):
        with open(POSTED_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return []


def save_posted(posted):
    with open(POSTED_FILE, "w", encoding="utf-8") as f:
        json.dump(posted, f, indent=2)


def clean_text(raw):
    text = BeautifulSoup(raw or "", "html.parser").get_text(" ", strip=True)
    return re.sub(r"\s+", " ", text).strip()


def fetch_newest_unposted(posted_urls):
    resp = requests.get(FEED_URL, timeout=30)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)

    items = []
    for item in root.findall(".//item"):
        title = clean_text(item.findtext("title"))
        link = (item.findtext("link") or "").strip()
        summary = clean_text(item.findtext("description"))
        if link and link not in posted_urls:
            items.append({"title": title, "link": link, "summary": summary})

    if not items:
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall(".//atom:entry", ns):
            title = clean_text(entry.findtext("atom:title", default="", namespaces=ns))
            link_el = entry.find("atom:link", ns)
            link = (link_el.attrib.get("href", "") if link_el is not None else "").strip()
            summary = clean_text(
                entry.findtext("atom:summary", default="", namespaces=ns)
                or entry.findtext("atom:content", default="", namespaces=ns)
            )
            if link and link not in posted_urls:
                items.append({"title": title, "link": link, "summary": summary})

    if not items:
        raise RuntimeError("No new unposted pages found in feed.xml.")
    return items[0]


def get_pin_url(page_url):
    path = urlparse(page_url).path.strip("/")
    pin_url = f"https://nomadutilities.com/images/pins/{path}.jpg"
    try:
        r = requests.head(pin_url, timeout=15, allow_redirects=True)
        if r.status_code == 200:
            return pin_url
    except Exception:
        pass
    return None


def post_to_tumblr(item):
    client = pytumblr.TumblrRestClient(
        os.environ["TUMBLR_CONSUMER_KEY"],
        os.environ["TUMBLR_CONSUMER_SECRET"],
        os.environ["TUMBLR_TOKEN"],
        os.environ["TUMBLR_SECRET"],
    )
    blog = os.environ["TUMBLR_BLOG"].strip()
    title_clean = item["title"].replace(" | Nomad Utilities", "").strip()
    utm_link = f"{item['link']}?utm_source=tumblr&utm_medium=social"
    tags = ["digital nomad", "remote work", "expat", "travel tools", "nomad utilities"]

    pin_url = get_pin_url(item["link"])
    if pin_url:
        caption = (
            f"<p><strong>{title_clean}</strong></p>"
            f"<p>{item['summary']}</p>"
            f'<p><a href="{utm_link}">Read the full guide on Nomad Utilities &rarr;</a></p>'
        )
        res = client.create_photo(
            blog,
            state=POST_STATE,
            tags=tags,
            caption=caption,
            link=utm_link,
            source=pin_url,
        )
    else:
        res = client.create_link(
            blog,
            state=POST_STATE,
            title=title_clean,
            url=utm_link,
            description=item["summary"],
            tags=tags,
        )

    if isinstance(res, dict) and res.get("meta", {}).get("status", 200) >= 400:
        raise RuntimeError(f"Tumblr API error: {res}")
    print("Tumblr post created:", res)


def main():
    posted = load_posted()
    item = fetch_newest_unposted(set(posted))
    print("Selected page for Tumblr:", item["title"], item["link"])

    post_to_tumblr(item)

    posted.append(item["link"])
    save_posted(posted)


if __name__ == "__main__":
    main()

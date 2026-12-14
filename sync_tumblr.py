import html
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
POST_STATE = "published"
TITLE_SUFFIX = " | Nomad Utilities"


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


def clean_url(url):
    """Drop tracking parameters (the feed links carry Pinterest UTM tags)."""
    return (url or "").split("#")[0].split("?")[0].strip()


def url_key(url):
    return clean_url(url).rstrip("/")


def clean_title(title):
    """Remove the brand suffix and the feed's category tag (e.g. " | Travel power")."""
    title = (title or "").replace(TITLE_SUFFIX, "").strip()
    head = title.split(" | ")[0].strip()
    return head if len(head) >= 15 else title


def build_tags(item):
    """Tags that match the page: brand tags, tags from the page type, and the topic itself."""
    parts = [p for p in urlparse(item["link"]).path.strip("/").split("/") if p]
    text = (item["title"] + " " + item["link"]).lower()
    tags = ["digital nomad", "nomad utilities"]
    section = parts[0] if parts else ""
    if section == "portable-power":
        tags += ["portable power", "power station", "off grid"]
    elif section == "tools":
        tags += ["travel tech", "remote work"]
    else:
        tags += ["remote work", "travel tools"]
    if "esim" in text or "sim" in parts:
        tags.append("esim")
    if "vpn" in text:
        tags.append("vpn")
    topic = re.split(r"[:|(]", clean_title(item["title"]))[0].strip().lower()
    if 3 <= len(topic) <= 40:
        tags.append(topic.replace(",", ""))
    return list(dict.fromkeys(tags))[:10]


def fetch_newest_unposted(posted_urls):
    posted_urls = {url_key(u) for u in posted_urls}
    resp = requests.get(FEED_URL, timeout=30)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)

    items = []
    for item in root.findall(".//item"):
        title = clean_text(item.findtext("title"))
        link = clean_url(item.findtext("link"))
        summary = clean_text(item.findtext("description"))
        img = item.find("{http://search.yahoo.com/mrss/}content")
        if img is None:
            img = item.find("enclosure")
        image = (img.attrib.get("url", "") if img is not None else "").strip()
        if link and url_key(link) not in posted_urls:
            items.append({"title": title, "link": link, "summary": summary, "image": image})

    if not items:
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall(".//atom:entry", ns):
            title = clean_text(entry.findtext("atom:title", default="", namespaces=ns))
            link_el = entry.find("atom:link", ns)
            link = clean_url(link_el.attrib.get("href", "") if link_el is not None else "")
            summary = clean_text(
                entry.findtext("atom:summary", default="", namespaces=ns)
                or entry.findtext("atom:content", default="", namespaces=ns)
            )
            if link and url_key(link) not in posted_urls:
                items.append({"title": title, "link": link, "summary": summary})

    if not items:
        raise RuntimeError("No new unposted pages found in feed.xml.")
    return items[0]


def get_pin_url(page_url, feed_image=""):
    # The feed names each article's pin image (media:content); older pins used the page path.
    path = urlparse(page_url).path.strip("/")
    for pin_url in (feed_image, f"https://nomadutilities.com/images/pins/{path.replace('/', '--')}.jpg"):
        if not pin_url:
            continue
        try:
            r = requests.get(pin_url, timeout=15, stream=True)
            if r.status_code == 200 and "image" in r.headers.get("Content-Type", ""):
                return pin_url
        except Exception:
            pass

    try:
        page = requests.get(page_url, timeout=20)
        if page.status_code == 200:
            soup = BeautifulSoup(page.text, "html.parser")
            og = soup.find("meta", property="og:image")
            if og and og.get("content"):
                return og["content"].strip()
    except Exception:
        pass
    return None


def post_to_tumblr(item):
    client = pytumblr.TumblrRestClient(
        os.environ["TUMBLR_CONSUMER_KEY"].strip(),
        os.environ["TUMBLR_CONSUMER_SECRET"].strip(),
        os.environ["TUMBLR_TOKEN"].strip(),
        os.environ["TUMBLR_SECRET"].strip(),
    )

    info = client.info()
    available = [b["name"] for b in info.get("user", {}).get("blogs", [])]
    print("Available Tumblr blogs on this account:", available)

    raw_blog = os.environ.get("TUMBLR_BLOG", "").strip() or "nomadutilities"  # secret may be unset
    blog = urlparse(raw_blog).netloc or raw_blog.strip("/")
    blog_short = blog.replace(".tumblr.com", "")
    if blog_short not in available:
        raise RuntimeError(f"Blog {blog_short!r} is not on this Tumblr account {available}; "
                           "check the TUMBLR_BLOG secret. Not posting to a different blog.")

    title_clean = clean_title(item["title"])
    utm_link = f"{clean_url(item['link'])}?utm_source=tumblr&utm_medium=social"
    tags = build_tags(item)

    pin_url = get_pin_url(clean_url(item["link"]), item.get("image", ""))
    caption = (
        f"<p><strong>{html.escape(title_clean)}</strong></p>"
        f"<p>{html.escape(item['summary'])}</p>"
        f'<p><a href="{html.escape(utm_link)}">Read the full guide on Nomad Utilities &rarr;</a></p>'
    )
    print("Title:", title_clean, "| tags:", tags, "| image:", pin_url)

    if pin_url:
        res = client.create_photo(
            blog, state=POST_STATE, tags=tags, caption=caption, link=utm_link, source=pin_url
        )
    else:
        # No article image: post a link card rather than an unrelated stock picture.
        res = client.create_link(
            blog, state=POST_STATE, title=title_clean, url=utm_link, description=item["summary"], tags=tags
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

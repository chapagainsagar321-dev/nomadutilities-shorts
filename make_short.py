"""Build and upload a vertical Short for the newest unposted article."""
import os
import re
from urllib.parse import urlparse

import requests

import video_kit as vk

# ------------------------------------------------------------- brand --
FEED_URL = "https://nomadutilities.com/feed.xml"
SITE = "nomadutilities.com"
TITLE_SUFFIX = " | Nomad Utilities"
BRAND_WORDS = ("nomad", "utilities")
BRAND_LABEL = "Nomad Utilities"
ACCENT = (45, 212, 191, 255)
CTA_SPOKEN = "Check current rules and fees before you travel, and get the full guide on nomadutilities.com."
CTA_HEADING = "Full guide at nomadutilities.com"
CTA_SUB = "Verify before you travel"
DESC_DISCLAIMER = "Always verify current requirements and fees before you book."
HASHTAGS = "#DigitalNomad #RemoteWork #NomadLife #TravelTools #Shorts"
BASE_TAGS = ["digital nomad", "nomad utilities", "remote work", "expat tips", "travel tools"]
CATEGORY_ID = "19"
# ----------------------------------------------------------------------

POSTED_FILE = "posted.json"
PRIVACY_STATUS = "public"
W, H = 1080, 1920


def fetch_pin_image(page_url):
    path = urlparse(page_url.split("?")[0]).path.strip("/")
    try:
        r = requests.get(f"https://{SITE}/images/pins/{path}.jpg", timeout=20)
    except requests.RequestException:
        return None
    if r.status_code == 200 and len(r.content) > 5000:
        out = vk.build_path("pin.jpg")
        with open(out, "wb") as f:
            f.write(r.content)
        return out
    return None


def build_copy(item):
    title = item["title"].replace(TITLE_SUFFIX, "").strip()
    if len(title.split(" | ")[0].strip()) >= 15:
        title = title.split(" | ")[0].strip()
    facts = [s for s in vk.sentences(item["summary"]) if len(s) > 20]
    fact = facts[0] if facts else item["summary"][:180]
    if len(fact) > 180:
        fact = fact[:177].rsplit(" ", 1)[0] + "..."
    suffix = " #Shorts"
    yt_title = title[:70 - len(suffix)].rstrip(" -:|") + suffix
    if yt_title.isupper():
        yt_title = yt_title.title()
    link = item["link"].split("?")[0]
    desc = (f"{fact}\n\n{DESC_DISCLAIMER}\n\n"
            f"Full guide: {link}?utm_source=youtube&utm_medium=shorts\n\n"
            f"Made with AI-generated footage.\n\n{HASHTAGS}")
    words = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", title)]
    return {
        "title": title, "fact": fact,
        "parts": [title + ".", fact, CTA_SPOKEN],
        "body": {
            "snippet": {"title": yt_title, "description": desc, "categoryId": CATEGORY_ID,
                        "tags": list(dict.fromkeys(BASE_TAGS + words))[:12]},
            "status": {"privacyStatus": PRIVACY_STATUS, "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": True},
        },
    }


def main():
    youtube = vk.youtube_client() if os.environ.get("YT_REFRESH_TOKEN") or not vk.DRY_RUN else None
    posted = vk.load_json(POSTED_FILE, [])
    item = vk.choose_item(vk.fetch_feed(FEED_URL), posted, "short", BRAND_WORDS)
    print("Selected page:", item["title"], item["link"])

    copy = build_copy(item)
    paths, _ = vk.synth_voices(copy["parts"], prefix="short_voice")
    durs = [vk.audio_duration(p) + 0.45 for p in paths]
    durs[0] = max(durs[0], 4.0)
    durs[-1] += 0.8
    # Shorts should stay snappy but long enough to watch: 18 to 58 seconds.
    total = sum(durs)
    if total < 18:
        durs[1] += 18 - total
    total = min(sum(durs), 58.0)
    ends = [durs[0], durs[0] + durs[1], total]
    narration = vk.build_narration(paths, durs, vk.build_path("short_narration.wav"))

    pin = fetch_pin_image(item["link"])
    fixed = {}
    if pin:
        w, h, _ = vk.probe(pin)
        fixed[1] = {"path": pin, "kind": "still", "w": w, "h": h, "dur": 0.0, "portrait": h > w, "fit": True}

    cards = [
        vk.lower_third_9x16(BRAND_LABEL, copy["title"], None, ACCENT, vk.build_path("card_hook.png"),
                            heading_size=70, heading_lines=5),
        vk.lower_third_9x16("Quick fact", copy["fact"], None, ACCENT, vk.build_path("card_fact.png"),
                            heading_size=52, heading_lines=6),
        vk.lower_third_9x16(BRAND_LABEL, CTA_HEADING, CTA_SUB, ACCENT, vk.build_path("card_cta.png"),
                            heading_size=62, sub_color=ACCENT),
    ]
    starts = [0.0, ends[0], ends[1]]
    overlays = [(c, s + 0.1, e - 0.1) for c, s, e in zip(cards, starts, ends)]

    media = vk.find_media()
    segments = vk.render_broll_track(media, ends, W, H, fixed=fixed, prefix="sseg")
    out = vk.compose_video(segments, overlays, narration, total, W, H, "output.mp4", music=vk.pick_music())
    print(f"Short length: {total:.1f}s")
    print("Title:", copy["body"]["snippet"]["title"])
    if vk.DRY_RUN:
        vk.preview_sheet(out)
        print("DRY_RUN: skipping upload and logs")
        return
    vk.upload(youtube, out, copy["body"])
    if vk.TEST_UPLOAD:
        print("TEST_UPLOAD: not recording this video in the logs")
        return
    posted.append(item["link"])
    vk.save_json(POSTED_FILE, posted)
    vk.record_topic(item, "short")


if __name__ == "__main__":
    main()

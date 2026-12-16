"""Build and upload a vertical Short for the newest unposted article."""
import os

import topics
import video_kit as vk

# ------------------------------------------------------------- brand --
FEED_URL = "https://nomadutilities.com/feed.xml"
SITE = "nomadutilities.com"
TITLE_SUFFIX = " | Nomad Utilities"
BRAND_WORDS = ("nomad", "utilities")
BRAND_LABEL = "Nomad Utilities"
ACCENT = (45, 212, 191, 255)
CTA_SPOKEN = "Full guide on nomadutilities.com."
CTA_HEADING = "Full guide at nomadutilities.com"
CTA_SUB = "Verify before you travel"
DESC_DISCLAIMER = "Always verify current requirements and fees before you book."
HASHTAGS = "#DigitalNomad #RemoteWork #NomadLife #Shorts"
BASE_TAGS = ["digital nomad", "nomad utilities", "remote work", "expat tips", "travel tools"]
CATEGORY_ID = "19"
# ----------------------------------------------------------------------

POSTED_FILE = "posted.json"
PRIVACY_STATUS = "public"
W, H = 1080, 1920
MAX_POINTS = 3
MAX_LEN = 58.0          # Shorts must stay under 60 seconds
CAPTION_Y = 900         # caption centre: mid-frame, clear of the lower-third card
VOICE_RATE = "+6%"      # a touch quicker than the default suits Shorts


def clean_title(raw):
    title = raw.replace(TITLE_SUFFIX, "").strip()
    head = title.split(" | ")[0].strip()
    return head if len(head) >= 15 else title


def build_copy(item, main, page_text, n_points):
    title = vk.fix_brand(clean_title(item["title"]), item["link"], page_text)
    if title.isupper():
        title = title.title()
    points = vk.extract_points(main, item["summary"], n=n_points)
    topic = vk.topic_copy(item, title, topics.RULES, len(points), topics.DEFAULT)
    link = item["link"].split("?")[0]
    hashtags = vk.hashtag_line(topic["hashtags"], HASHTAGS)
    bullets = "\n".join(f"• {p['text']}" for p in points)
    lead = (vk.sentences(item["summary"]) or [item["summary"]])[0]
    desc = (f"{topic['hook']}\n\n{bullets}\n\n{lead}\n\n"
            f"Full guide: {link}?utm_source=youtube&utm_medium=shorts\n\n{DESC_DISCLAIMER}\n\n"
            f"Made with AI-generated footage.\n\n{hashtags}")
    return {
        "title": title, "hook": topic["hook"], "points": points,
        "spoken": [topic["hook"]] + [vk.spoken(p["text"]) for p in points] + [CTA_SPOKEN],
        "body": {
            "snippet": {"title": (topic.get("title") or title)[:95].rstrip(" -:|"), "description": desc[:4900], "categoryId": CATEGORY_ID,
                        "tags": vk.video_tags(BASE_TAGS, title, topic)},
            "status": {"privacyStatus": PRIVACY_STATUS, "selfDeclaredMadeForKids": False,
                       "containsSyntheticMedia": True},
        },
    }


def main():
    youtube = vk.youtube_client() if os.environ.get("YT_REFRESH_TOKEN") or not vk.DRY_RUN else None
    posted = vk.load_json(POSTED_FILE, [])
    item = vk.choose_item(vk.fetch_feed(FEED_URL), posted, "short", BRAND_WORDS,
                          low_priority=getattr(topics, "LOW_PRIORITY_SHORTS", ()))
    print("Selected page:", item["title"], item["link"])
    soup, page = vk.page_soup(item["link"].split("?")[0])
    page_text = page.get_text(" ") if page else ""

    # Hook, up to 3 points from the page, short call to action. Drop a point if it runs long.
    n = MAX_POINTS
    while True:
        copy = build_copy(item, page, page_text, n)
        paths, _ = vk.synth_voices(copy["spoken"], prefix="short_voice", rate=VOICE_RATE)
        durs = [vk.audio_duration(p) + 0.45 for p in paths]
        durs[0] = max(durs[0], 2.4)
        durs[-1] += 0.6
        if sum(durs) <= MAX_LEN or len(copy["points"]) <= 1:
            break
        n = len(copy["points"]) - 1
        print(f"Short would run {sum(durs):.1f}s; retrying with {n} points")
    total = min(sum(durs), MAX_LEN)
    starts = [sum(durs[:i]) for i in range(len(durs))]
    ends = starts[1:] + [total]
    narration = vk.build_narration(paths, durs, vk.build_path("short_narration.wav"))
    print("Hook:", copy["hook"])

    cards = [vk.lower_third_9x16(BRAND_LABEL, copy["hook"], None, ACCENT, vk.build_path("card_hook.png"),
                                 heading_size=74, heading_lines=4)]
    for i, pt in enumerate(copy["points"], start=1):
        cards.append(vk.lower_third_9x16(f"{i} of {len(copy['points'])}", pt["heading"], None, ACCENT,
                                         vk.build_path(f"card_point{i}.png"), heading_size=56, heading_lines=2))
    cards.append(vk.lower_third_9x16(BRAND_LABEL, CTA_HEADING, CTA_SUB, ACCENT, vk.build_path("card_cta.png"),
                                     heading_size=62, sub_color=ACCENT))
    overlays = [(c, 0.0 if k == 0 else s + 0.1, e - 0.1) for k, (c, s, e) in enumerate(zip(cards, starts, ends))]
    # Word-by-word captions for the points (the hook and CTA are already on screen in full).
    captions = vk.write_captions([(copy["spoken"][k], paths[k], starts[k] + 0.15)
                                  for k in range(1, len(paths) - 1)],
                                 vk.build_path("captions.ass"), W, H, ACCENT, CAPTION_Y)

    media = vk.find_media()
    topical = vk.fetch_pixabay(vk.pick_queries(item, topics.BROLL_QUERIES, topics.DEFAULT_QUERIES), want=4)
    if topical:
        desc = copy["body"]["snippet"]["description"]
        copy["body"]["snippet"]["description"] = desc.replace(
            "Made with AI-generated footage.", "Made with AI-generated footage and clips from Pixabay.")
    pool = vk.broll_pool(media, topical)
    fixed = {}
    pin = vk.fetch_image(item.get("image"), "pin.jpg")
    if pin:
        w, h, _ = vk.probe(pin)
        fixed[len(cards) - 1] = {"path": pin, "kind": "still", "w": w, "h": h, "dur": 0.0,
                                 "portrait": h > w, "fit": True}
    segments = vk.render_broll_track(pool, ends, W, H, fixed=fixed, prefix="sseg")
    out = vk.compose_video(segments, overlays, narration, total, W, H, "output.mp4",
                           music=vk.pick_music(), captions=captions)
    print(f"Short length: {total:.1f}s")
    print("Title:", copy["body"]["snippet"]["title"])
    print(copy["body"]["snippet"]["description"])
    print("Tags:", copy["body"]["snippet"]["tags"])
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

"""Build and upload the 16:9 explainer video for the newest unposted article."""
import datetime as dt
import os
import random
import re

import topics
import video_kit as vk

# ------------------------------------------------------------- brand --
FEED_URL = "https://nomadutilities.com/feed.xml"
SITE = "nomadutilities.com"
TITLE_SUFFIX = " | Nomad Utilities"
BRAND_WORDS = ("nomad", "utilities")
ACCENT = (45, 212, 191, 255)
INTRO_LABEL = "Nomad Utilities Guide"
SECTION_LABEL = "Step {i} of {n}"
OUTRO = {
    "label": "Full Tools & Checklists",
    "heading": "Get the full guide on nomadutilities.com",
    "key": "Link in the description. Always verify current rules and fees before you travel.",
    "spoken": "Get the full guide and verify current rules using the link in the description below on nomadutilities.com.",
}
DESC_LINK_LABEL = "Full guide & tools"
DESC_DISCLAIMER = "Always verify current rules, fees, and requirements before you travel."
HASHTAGS = "#DigitalNomad #RemoteWork #NomadUtilities #ExpatTips"
BASE_TAGS = ["digital nomad", "nomad utilities", "remote work", "expat tips", "travel tools"]
CATEGORY_ID = "19"  # Travel & Events
# ----------------------------------------------------------------------

POSTED_FILE = "posted_long.json"
PRIVACY_STATUS = "public"
W, H = 1920, 1080
MAX_SECTIONS = 5
SECTION_CHARS = 420     # narration per section, cut at a sentence boundary
MIN_CHAPTER = 10.5      # YouTube ignores chapters shorter than 10 seconds
# Page types whose prices and terms change: the year in the title tells viewers it's current.
YEAR_SECTIONS = ("/compare/", "/versus/", "/providers/", "/pricing-history/", "/portable-power/",
                 "/remote-business/", "/tutorials/", "/services/", "/countries/", "/markets/", "/migrate/")


def clean_title(raw):
    """Drop the brand suffix and any trailing ' | Category' part."""
    title = raw.replace(TITLE_SUFFIX, "").strip()
    head = title.split(" | ")[0].strip()
    return head if len(head) >= 15 else title


def key_line(text):
    first = (vk.sentences(text) or [text])[0]
    return first


def build_slides(item, sections, title):
    summary = vk.trim_to_sentences(item["summary"], 260)
    slides = [{"label": INTRO_LABEL, "heading": title, "key": key_line(summary),
               "spoken": f"{title}. {summary}", "chapter": "Intro"}]
    for i, sec in enumerate(sections, start=1):
        slides.append({"label": SECTION_LABEL.format(i=i, n=len(sections)), "heading": sec["heading"],
                       "key": key_line(sec["body"]), "spoken": f"{sec['heading']}. {sec['body']}",
                       "chapter": sec["heading"]})
    slides.append({**OUTRO, "chapter": None})
    return title, slides


def fmt_ts(sec):
    return f"{int(sec // 60):02d}:{int(sec % 60):02d}"


def time_slides(slides):
    """Duration per slide from its narration; chapter slides get at least 10.5 s."""
    paths, voice = vk.synth_voices([s["spoken"] for s in slides])
    t = 0.0
    for s, p in zip(slides, paths):
        d = vk.audio_duration(p) + 0.75
        if s["chapter"]:
            d = max(d, MIN_CHAPTER)
        s.update(audio=p, start=t, duration=d)
        t += d
    return t


def chapters(slides):
    marks = [(s["start"], s["chapter"]) for s in slides if s["chapter"]]
    if len(marks) < 3:
        return ""
    return "\n".join(f"{fmt_ts(t)} {name[:60]}" for t, name in marks)


def thumbnail_source(media, topical):
    """A committed landscape still (on-brand art); a clip frame only if there are none.
    Stock-footage frames make poor thumbnails (a random mid-clip frame is often off-topic)."""
    stills = [m for m in media if m["kind"] == "still" and not m["portrait"]]
    if stills:
        return random.choice(stills)["path"]
    clips = [m for m in topical if not m["portrait"]] or topical or [m for m in media if m["kind"] == "clip"]
    clip = random.choice(clips)
    out = vk.build_path("thumb_frame.jpg")
    vk.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{clip['dur'] / 2:.2f}", "-i", clip["path"],
            "-frames:v", "1", out])
    return out


def search_title(title, item):
    """Title for search: brand restored (done earlier) and the year on price-sensitive pages."""
    year = str(dt.date.today().year)
    path = "/" + item["link"].split("://", 1)[-1].split("/", 1)[-1]
    if year not in title and not re.search(r"\b20\d\d\b", title) and path.startswith(YEAR_SECTIONS) \
            and len(title) + 7 <= 95:
        title = f"{title} ({year})"
    return title[:95].rstrip(" -:|")


def youtube_body(title, item, chap, topic, pixabay=False):
    yt_title = search_title(title, item)
    if yt_title.isupper():
        yt_title = yt_title.title()
    link = item["link"].split("?")[0]
    desc = (f"{item['summary']}\n\n{DESC_LINK_LABEL}: {link}?utm_source=youtube&utm_medium=video_description\n\n"
            f"{DESC_DISCLAIMER}\n\n")
    if chap:
        desc += f"Chapters:\n{chap}\n\n"
    footage = "AI-generated background footage and clips from Pixabay" if pixabay else "AI-generated background footage"
    desc += f"Made with {footage}.\n\n{vk.hashtag_line(topic['hashtags'], HASHTAGS)}"
    tags = vk.video_tags(BASE_TAGS, title, topic)
    return {
        "snippet": {"title": yt_title, "description": desc[:4900], "tags": tags, "categoryId": CATEGORY_ID},
        "status": {"privacyStatus": PRIVACY_STATUS, "selfDeclaredMadeForKids": False,
                   "containsSyntheticMedia": True},
    }


def main():
    youtube = vk.youtube_client() if os.environ.get("YT_REFRESH_TOKEN") or not vk.DRY_RUN else None
    posted = vk.load_json(POSTED_FILE, [])
    item = vk.choose_item(vk.fetch_feed(FEED_URL), posted, "long", BRAND_WORDS)
    print("Selected page for 16:9 video:", item["title"], item["link"])

    soup, page = vk.page_soup(item["link"].split("?")[0])
    title = vk.fix_brand(clean_title(item["title"]), item["link"], page.get_text(" ") if page else "")
    sections = vk.extract_sections(page, item["summary"], MAX_SECTIONS, SECTION_CHARS)
    topic = vk.topic_copy(item, title, topics.RULES, len(sections), topics.DEFAULT)
    title, slides = build_slides(item, sections, title)
    total = time_slides(slides)
    print(f"Video length: {total:.1f}s across {len(slides)} slides")

    overlays = []
    for i, s in enumerate(slides):
        png = vk.lower_third_16x9(s["label"], s["heading"], s["key"], ACCENT, vk.build_path(f"slide_{i}.png"))
        overlays.append((png, s["start"] + 0.15, s["start"] + s["duration"] - 0.1))
    narration = vk.build_narration([s["audio"] for s in slides], [s["duration"] for s in slides],
                                   vk.build_path("narration.wav"))
    media = vk.find_media()
    topical = vk.fetch_pixabay(vk.pick_queries(item, topics.BROLL_QUERIES, topics.DEFAULT_QUERIES), want=5)
    pool = vk.broll_pool(media, topical, keep_stock=4)
    segments = vk.render_broll_track(pool, [sl["start"] + sl["duration"] for sl in slides], W, H)
    out = vk.compose_video(segments, overlays, narration, total, W, H, "output_long.mp4", music=vk.pick_music())
    thumb = vk.make_thumbnail(thumbnail_source(media, topical), topic["thumb"], INTRO_LABEL, ACCENT,
                              "thumbnail_long.jpg", sub=topic["sub"])

    body = youtube_body(title, item, chapters(slides), topic, pixabay=bool(topical))
    print("Title:", body["snippet"]["title"])
    print(body["snippet"]["description"])
    print("Tags:", body["snippet"]["tags"])
    if vk.DRY_RUN:
        vk.preview_sheet(out)
        vk.print_image(thumb, "THUMB")
        print("DRY_RUN: skipping upload and logs")
        return
    vk.upload(youtube, out, body, thumbnail=thumb)
    if vk.TEST_UPLOAD:
        print("TEST_UPLOAD: not recording this video in the logs")
        return
    posted.append(item["link"])
    vk.save_json(POSTED_FILE, posted)
    vk.record_topic(item, "long")


if __name__ == "__main__":
    main()

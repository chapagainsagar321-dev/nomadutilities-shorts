"""Build and upload the 16:9 explainer video for the newest unposted article."""
import os
import random
import re

from bs4 import BeautifulSoup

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
SKIP_HEADINGS = ["related", "table of contents", "faq", "comment", "share", "newsletter", "about the author"]


def _section_text(head, stop, scope):
    parts = []
    for el in head.find_all_next(True):
        if el.name in stop:
            break
        if scope is not None and scope not in el.parents:
            break
        if el.name in ("p", "li", "dd") and not el.find(["p", "li"]):
            txt = re.sub(r"^\d{1,2}[.)]?\s+", "", vk.clean_text(el.get_text(" ")))
            if len(txt) > 25:
                parts.append(txt if txt[-1] in ".!?" else txt + ".")
        if len(" ".join(parts)) > SECTION_CHARS:
            break
    return " ".join(parts)


def extract_sections(page_url, fallback_summary):
    """Up to MAX_SECTIONS (heading, narration) pairs from the article.

    Uses h2 sections; pages with too few h2s (tools, research files) fall back to h3s.
    """
    sections = []
    try:
        soup = BeautifulSoup(vk.fetch_page(page_url), "html.parser")
        main = soup.find("main") or soup.find("article") or soup.body
        for level, stop in (("h2", ("h1", "h2")), ("h3", ("h1", "h2", "h3"))):
            found = []
            for head in (main.find_all(level) if main else []):
                heading = vk.clean_text(head.get_text())
                if len(heading) < 5 or any(s in heading.lower() for s in SKIP_HEADINGS):
                    continue
                body = _section_text(head, stop, main)
                if len(body) > 60:
                    found.append({"heading": heading, "body": vk.trim_to_sentences(body, SECTION_CHARS)})
                if len(found) == MAX_SECTIONS:
                    break
            print(f"Page outline: {len(found)} usable {level} sections")
            if len(found) > len(sections):
                sections = found
            if len(sections) >= 3:
                break
        if len(sections) < 3 and main:
            # Tool pages often keep their content in FAQ accordions (details/summary or dt/dd).
            before = len(sections)
            for q in main.find_all(["summary", "dt"]):
                question = vk.clean_text(q.get_text(" "))
                if q.name == "summary" and q.parent is not None:
                    answer = vk.clean_text(q.parent.get_text(" ")).replace(question, "", 1)
                else:
                    dd = q.find_next_sibling("dd")
                    answer = vk.clean_text(dd.get_text(" ")) if dd else ""
                if len(question) > 8 and len(answer) > 40 and all(question != x["heading"] for x in sections):
                    sections.append({"heading": question, "body": vk.trim_to_sentences(answer, SECTION_CHARS)})
                if len(sections) == MAX_SECTIONS:
                    break
            if len(sections) > before:
                # The questions replace a catch-all FAQ heading that would repeat their answers.
                sections = [x for x in sections if "frequently asked" not in x["heading"].lower()] or sections
            print(f"Page outline: {len(sections)} sections after FAQ items")
    except Exception as e:
        print("Page parse fallback:", e)
    if not sections:
        sections = [{"heading": "Key Takeaway", "body": vk.trim_to_sentences(fallback_summary, SECTION_CHARS)}]
    for sec in sections:
        print("  section:", sec["heading"])
    return sections


def clean_title(raw):
    """Drop the brand suffix and any trailing ' | Category' part."""
    title = raw.replace(TITLE_SUFFIX, "").strip()
    head = title.split(" | ")[0].strip()
    return head if len(head) >= 15 else title


def key_line(text):
    first = (vk.sentences(text) or [text])[0]
    return first


def build_slides(item, sections):
    title = clean_title(item["title"])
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


def thumbnail_source(media):
    stills = [m for m in media if m["kind"] == "still" and not m["portrait"]]
    if stills:
        return random.choice(stills)["path"]
    clip = random.choice([m for m in media if m["kind"] == "clip"])
    out = vk.build_path("thumb_frame.jpg")
    vk.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{clip['dur'] / 2:.2f}", "-i", clip["path"],
            "-frames:v", "1", out])
    return out


def youtube_body(title, item, chap):
    yt_title = title[:95].rstrip(" -:|")
    if yt_title.isupper():
        yt_title = yt_title.title()
    link = item["link"].split("?")[0]
    desc = (f"{DESC_LINK_LABEL}: {link}?utm_source=youtube&utm_medium=video_description\n\n"
            f"{item['summary']}\n\n{DESC_DISCLAIMER}\n\n")
    if chap:
        desc += f"Chapters:\n{chap}\n\n"
    desc += f"Made with AI-generated background footage.\n\n{HASHTAGS}"
    words = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", title)]
    tags = list(dict.fromkeys(BASE_TAGS + words))[:12]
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

    sections = extract_sections(item["link"], item["summary"])
    title, slides = build_slides(item, sections)
    total = time_slides(slides)
    print(f"Video length: {total:.1f}s across {len(slides)} slides")

    overlays = []
    for i, s in enumerate(slides):
        png = vk.lower_third_16x9(s["label"], s["heading"], s["key"], ACCENT, vk.build_path(f"slide_{i}.png"))
        overlays.append((png, s["start"] + 0.15, s["start"] + s["duration"] - 0.1))
    narration = vk.build_narration([s["audio"] for s in slides], [s["duration"] for s in slides],
                                   vk.build_path("narration.wav"))
    media = vk.find_media()
    segments = vk.render_broll_track(media, [sl["start"] + sl["duration"] for sl in slides], W, H)
    out = vk.compose_video(segments, overlays, narration, total, W, H, "output_long.mp4", music=vk.pick_music())
    thumb = vk.make_thumbnail(thumbnail_source(media), title, INTRO_LABEL, ACCENT, "thumbnail_long.jpg")

    body = youtube_body(title, item, chapters(slides))
    print("Title:", body["snippet"]["title"])
    print(body["snippet"]["description"])
    if vk.DRY_RUN:
        vk.preview_sheet(out)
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

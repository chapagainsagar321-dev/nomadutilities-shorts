import json
import os
import random
import re
import subprocess
import textwrap
import time
import xml.etree.ElementTree as ET

import requests
from bs4 import BeautifulSoup
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from PIL import Image, ImageDraw, ImageFont

FEED_URL = "https://nomadutilities.com/feed.xml"
POSTED_FILE = "posted_long.json"
PRIVACY_STATUS = "unlisted"  # Switch to "public" after checking your first test!
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
FONT_REG_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"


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
    replacements = {
        "\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"',
        "\u2013": "-", "\u2014": "-", "\u00a0": " ", "\u2026": "...",
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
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


def extract_sections(page_url, fallback_summary):
    sections = []
    try:
        r = requests.get(page_url, timeout=25)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, "html.parser")
        main = soup.find("main") or soup.find("article") or soup.body
        if main:
            for h2 in main.find_all("h2"):
                heading = clean_text(h2.get_text())
                if not heading or len(heading) < 5:
                    continue
                if any(skip in heading.lower() for skip in ["related", "table of contents", "faq", "comment"]):
                    continue
                body_parts = []
                for sib in h2.find_next_siblings():
                    if sib.name in ["h2", "h1"]:
                        break
                    if sib.name in ["p", "li"]:
                        txt = clean_text(sib.get_text())
                        if len(txt) > 25:
                            body_parts.append(txt)
                    if len(" ".join(body_parts)) > 220:
                        break
                if body_parts:
                    body = " ".join(body_parts)[:240]
                    if len(body) == 240:
                        body = body.rsplit(" ", 1)[0] + "..."
                    sections.append({"heading": heading, "body": body})
                if len(sections) == 3:
                    break
    except Exception as e:
        print("Page parse fallback:", e)

    if not sections:
        sections = [{"heading": "Key Takeaway", "body": fallback_summary[:240]}]
    return sections


def pick_broll():
    candidates = []
    for folder in ["broll", "."]:
        if os.path.isdir(folder):
            for fname in os.listdir(folder):
                if fname.lower().endswith(".mp4") and not fname.startswith("output"):
                    candidates.append(os.path.join(folder, fname))
    if not candidates:
        raise RuntimeError("No .mp4 B-roll clips found in repo.")
    random.shuffle(candidates)
    return candidates


def make_slide_png(heading, body, filename, accent=(45, 212, 191, 255), step_label=""):
    img = Image.new("RGBA", (1920, 1080), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    draw.rounded_rectangle([120, 120, 1800, 960], radius=36, fill=(15, 23, 42, 215), outline=(45, 212, 191, 120), width=3)

    font_tag = ImageFont.truetype(FONT_PATH, 30)
    font_h = ImageFont.truetype(FONT_PATH, 60)
    font_b = ImageFont.truetype(FONT_REG_PATH, 42)

    y = 200
    if step_label:
        draw.text((200, y), step_label.upper(), font=font_tag, fill=accent)
        y += 65

    h_lines = textwrap.wrap(heading, width=38)[:3]
    h_text = "\n".join(h_lines)
    draw.multiline_text((200, y), h_text, font=font_h, fill=(255, 255, 255, 255), spacing=14)
    y += len(h_lines) * 78 + 35

    if body:
        b_lines = textwrap.wrap(body, width=62)[:6]
        b_text = "\n".join(b_lines)
        draw.multiline_text((200, y), b_text, font=font_b, fill=(226, 232, 240, 255), spacing=18)

    img.save(filename)
    return filename


def generate_tts(text, audio_path):
    voices = ["en-US-AndrewNeural", "en-US-GuyNeural", "en-US-AriaNeural"]
    for attempt, voice in enumerate(voices):
        try:
            if attempt > 0:
                time.sleep(3 * attempt)
            subprocess.run(
                ["edge-tts", "--voice", voice, "--text", text, "--write-media", audio_path],
                check=True,
            )
            break
        except subprocess.CalledProcessError:
            if attempt == len(voices) - 1:
                from gtts import gTTS
                gTTS(text=text, lang="en").save(audio_path)
    time.sleep(1.5)
    dur = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", audio_path,
        ],
        text=True,
    ).strip()
    return max(3.5, float(dur) + 0.5)


def format_ts(seconds):
    m = int(seconds // 60)
    s = int(seconds % 60)
    return f"{m:02d}:{s:02d}"


def build_slides_and_audio(item, sections):
    title_clean = item["title"].replace(" | Nomad Utilities", "").strip()

    slides = [
        {
            "label": "Nomad Utilities Guide",
            "heading": title_clean,
            "body": item["summary"][:200],
            "spoken": f"{title_clean}. {item['summary'][:200]}",
        }
    ]

    for idx, sec in enumerate(sections, start=1):
        slides.append(
            {
                "label": f"Step {idx} of {len(sections)}",
                "heading": sec["heading"],
                "body": sec["body"],
                "spoken": f"{sec['heading']}. {sec['body']}",
            }
        )

    slides.append(
        {
            "label": "Full Tools & Checklists",
            "heading": "Get the full guide on nomadutilities.com",
            "body": "Click the full guide link in the description below, and always verify current rules and fees before you travel.",
            "spoken": "Get the full guide and verify current rules using the link in the description below on nomadutilities.com.",
        }
    )

    timestamps = []
    elapsed = 0.0
    for i, sl in enumerate(slides):
        sl["png"] = make_slide_png(sl["heading"], sl["body"], f"slide_{i}.png", step_label=sl["label"])
        sl["audio"] = f"voice_{i}.mp3"
        sl["duration"] = generate_tts(sl["spoken"], sl["audio"])
        timestamps.append(f"{format_ts(elapsed)} {sl['heading'][:60]}")
        elapsed += sl["duration"]

    return title_clean, slides, timestamps


def render_long_video(broll, slides, out_file="output_long.mp4"):
    n = len(slides)
    inputs = []
    for i, sl in enumerate(slides):
        clip = broll[i % len(broll)]
        inputs.extend(["-stream_loop", "-1", "-t", f"{sl['duration']:.2f}", "-i", clip])
    for sl in slides:
        inputs.extend(["-i", sl["png"]])
    for sl in slides:
        inputs.extend(["-i", sl["audio"]])

    filters = []
    concat_parts = []
    for i in range(n):
        png_idx = n + i
        aud_idx = 2 * n + i
        filters.append(
            f"[{i}:v]scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080,"
            f"setsar=1,fps=30,format=yuv420p[b{i}];"
            f"[b{i}][{png_idx}:v]overlay=0:0[v{i}];"
            f"[{aud_idx}:a]aformat=sample_rates=44100:channel_layouts=stereo[a{i}];"
        )
        concat_parts.append(f"[v{i}][a{i}]")

    filter_complex = "".join(filters) + "".join(concat_parts) + f"concat=n={n}:v=1:a=1[vout][aout]"

    cmd = [
        "ffmpeg", "-y",
        *inputs,
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "[aout]",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
        "-c:a", "aac", "-b:a", "192k", out_file,
    ]
    subprocess.run(cmd, check=True)


def upload_to_youtube(video_file, title_clean, item, timestamps):
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)

    yt_title = title_clean[:95].rstrip(" -:|")
    if yt_title.isupper():
        yt_title = yt_title.title()

    utm_link = f"{item['link']}?utm_source=youtube&utm_medium=video_description"
    chapters = "\n".join(timestamps)

    yt_description = (
        f"Full guide & tools: {utm_link}\n\n"
        f"{item['summary']}\n\n"
        f"Always verify current rules, fees, and requirements before you travel.\n\n"
        f"Chapters:\n{chapters}\n\n"
        f"Made with AI-generated background footage.\n\n"
        f"#DigitalNomad #RemoteWork #NomadUtilities #ExpatTips"
    )

    words = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", title_clean)]
    base_tags = ["digital nomad", "nomad utilities", "remote work", "expat tips", "travel tools"]
    tags = list(dict.fromkeys(base_tags + words))[:10]

    body = {
        "snippet": {
            "title": yt_title,
            "description": yt_description,
            "tags": tags,
            "categoryId": "19",  # Travel & Events
        },
        "status": {
            "privacyStatus": PRIVACY_STATUS,
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }

    media = MediaFileUpload(video_file, mimetype="video/mp4", resumable=True)
    request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = request.execute()
    print("Uploaded 16:9 video ID:", response["id"])
    return response["id"]


def main():
    posted = load_posted()
    item = fetch_newest_unposted(set(posted))
    print("Selected page for 16:9 video:", item["title"], item["link"])

    sections = extract_sections(item["link"], item["summary"])
    broll = pick_broll()
    title_clean, slides, timestamps = build_slides_and_audio(item, sections)
    render_long_video(broll, slides)
    upload_to_youtube("output_long.mp4", title_clean, item, timestamps)

    posted.append(item["link"])
    save_posted(posted)


if __name__ == "__main__":
    main()

import json
import os
import random
import re
import subprocess
import textwrap
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from PIL import Image, ImageDraw, ImageFont

FEED_URL = "https://nomadutilities.com/feed.xml"
POSTED_FILE = "posted.json"
PRIVACY_STATUS = "public"
FONT_PATH = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"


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


def fetch_pin_image(page_url, out_path="pin.jpg"):
    clean_page_url = page_url.split("?")[0]
    path = urlparse(clean_page_url).path.strip("/")
    pin_url = f"https://nomadutilities.com/images/pins/{path}.jpg"
    r = requests.get(pin_url, timeout=20)
    if r.status_code == 200 and len(r.content) > 5000:
        with open(out_path, "wb") as f:
            f.write(r.content)
        return out_path
    return None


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


def build_copy(item):
    title_clean = item["title"].replace(" | Nomad Utilities", "").strip()
    summary = item["summary"]
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", summary) if len(s.strip()) > 20]
    fact = sentences[0] if sentences else summary[:180]
    if len(fact) > 180:
        fact = fact[:177].rsplit(" ", 1)[0] + "..."

    suffix = " #Shorts"
    max_title = 70 - len(suffix)
    yt_title = title_clean[:max_title].rstrip(" -:|") + suffix
    if yt_title.isupper():
        yt_title = yt_title.title()

    voiceover = (
        f"{title_clean}. "
        f"{fact} "
        f"Check current rules and fees before you travel, and get the full guide on nomadutilities.com."
    )

    clean_link = item["link"].split("?")[0]
    yt_description = (
        f"{fact}\n\n"
        f"Always verify current requirements and fees before you book.\n\n"
        f"Full guide: {clean_link}?utm_source=youtube&utm_medium=shorts\n\n"
        f"Made with AI-generated footage.\n\n"
        f"#DigitalNomad #RemoteWork #NomadLife #TravelTools #Shorts"
    )

    words = [w.lower() for w in re.findall(r"[a-zA-Z]{4,}", title_clean)]
    base_tags = ["digital nomad", "nomad utilities", "remote work", "expat tips", "travel tools"]
    tags = list(dict.fromkeys(base_tags + words))[:10]

    return {
        "hook": title_clean,
        "fact": fact,
        "voiceover": voiceover,
        "yt_title": yt_title,
        "yt_description": yt_description,
        "tags": tags,
    }


def make_text_overlay(lines, filename, font_size=44, text_color=(255, 255, 255, 255), y_center=1360, box_alpha=145):
    img = Image.new("RGBA", (1080, 1920), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = ImageFont.truetype(FONT_PATH, font_size)

    text_block = "\n".join(lines)
    bbox = draw.multiline_textbbox((0, 0), text_block, font=font, spacing=14, align="center")
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]

    pad_x, pad_y = 32, 24
    x1 = max(40, (1080 - tw) // 2 - pad_x)
    x2 = min(1040, (1080 + tw) // 2 + pad_x)
    y1 = y_center - th // 2 - pad_y
    y2 = y_center + th // 2 + pad_y

    draw.rounded_rectangle([x1, y1, x2, y2], radius=22, fill=(15, 23, 42, box_alpha))
    draw.multiline_text(
        (540, y_center),
        text_block,
        font=font,
        fill=text_color,
        anchor="mm",
        spacing=14,
        align="center",
    )
    img.save(filename)
    return filename


def generate_voiceover(text, audio_path="voice.mp3"):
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

    dur = subprocess.check_output(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", audio_path,
        ],
        text=True,
    ).strip()
    return max(18.0, min(40.0, float(dur) + 0.8))


def render_video(broll_list, pin_path, copy_data, duration, out_file="output.mp4"):
    clip1 = broll_list[0]
    clip2 = broll_list[1] if len(broll_list) > 1 else broll_list[0]
    d1 = round(duration * 0.35, 2)
    d2 = round(duration * 0.40, 2)
    d3 = round(duration - d1 - d2, 2)

    hook_png = make_text_overlay(textwrap.wrap(copy_data["hook"], width=24)[:4], "hook.png", font_size=46, y_center=1360)
    fact_y = 1560 if pin_path else 1360
    fact_size = 36 if pin_path else 40
    fact_png = make_text_overlay(textwrap.wrap(copy_data["fact"], width=30)[:5], "fact.png", font_size=fact_size, y_center=fact_y, box_alpha=175)
    cta_png = make_text_overlay(
        ["Full guide at", "nomadutilities.com", "", "Verify before you travel"],
        "cta.png",
        font_size=42,
        text_color=(45, 212, 191, 255),
        y_center=1360,
    )

    if pin_path:
        mid_input = ["-loop", "1", "-t", str(d2), "-i", pin_path]
        mid_prep = (
            "[1:v]scale=1080:1920:force_original_aspect_ratio=decrease,"
            "pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=#0f172a,setsar=1,fps=30,format=yuv420p[b1];"
        )
    else:
        mid_input = ["-stream_loop", "-1", "-t", str(d2), "-i", clip2]
        mid_prep = (
            "[1:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
            "setsar=1,fps=30,format=yuv420p[b1];"
        )

    filter_complex = (
        "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,format=yuv420p[b0];"
        + mid_prep
        + "[2:v]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,setsar=1,fps=30,format=yuv420p[b2];"
        + "[b0][4:v]overlay=0:0[v0];"
        + "[b1][5:v]overlay=0:0[v1];"
        + "[b2][6:v]overlay=0:0[v2];"
        + "[v0][v1][v2]concat=n=3:v=1:a=0[vout]"
    )

    cmd = [
        "ffmpeg", "-y",
        "-stream_loop", "-1", "-t", str(d1), "-i", clip1,
        *mid_input,
        "-stream_loop", "-1", "-t", str(d3), "-i", clip2,
        "-i", "voice.mp3",
        "-i", hook_png,
        "-i", fact_png,
        "-i", cta_png,
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "3:a",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
        "-c:a", "aac", "-shortest", out_file,
    ]
    subprocess.run(cmd, check=True)


def upload_to_youtube(video_file, copy_data):
    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    youtube = build("youtube", "v3", credentials=creds)

    body = {
        "snippet": {
            "title": copy_data["yt_title"],
            "description": copy_data["yt_description"],
            "tags": copy_data["tags"],
            "categoryId": "19",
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
    print("Uploaded video ID:", response["id"])
    return response["id"]


def main():
    posted = load_posted()
    item = fetch_newest_unposted(set(posted))
    print("Selected page:", item["title"], item["link"])

    broll = pick_broll()
    pin_path = fetch_pin_image(item["link"])
    copy_data = build_copy(item)
    duration = generate_voiceover(copy_data["voiceover"])
    render_video(broll, pin_path, copy_data, duration)
    upload_to_youtube("output.mp4", copy_data)

    posted.append(item["link"])
    save_posted(posted)


if __name__ == "__main__":
    main()

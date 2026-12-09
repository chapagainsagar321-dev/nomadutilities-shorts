"""Shared helpers for the automated YouTube long videos and Shorts.

This file is identical in every channel repo. Brand settings (feed URL,
accent colour, copy) live in make_long.py / make_short.py.
"""
import datetime as dt
import glob
import json
import os
import random
import re
import subprocess
import time
import xml.etree.ElementTree as ET
from urllib.parse import urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup
from PIL import Image, ImageDraw, ImageFilter, ImageFont

BUILD_DIR = "build"
FPS = 30
FADE = 0.5  # seconds of crossfade between b-roll segments
DRY_RUN = os.environ.get("DRY_RUN", "").lower() in ("1", "true", "yes")
# Test upload: real upload, but private, marked [Test], and not written to the logs.
TEST_UPLOAD = os.environ.get("TEST_UPLOAD", "").lower() in ("1", "true", "yes")
OFFLINE_TTS = os.environ.get("OFFLINE_TTS", "").lower() in ("1", "true", "yes")
TOPIC_LOG = "topic_log.json"
TOPIC_WINDOW_DAYS = 7

MEDIA_DIRS = [".", "broll", "images", ".github/workflows"]
VIDEO_EXT = (".mp4", ".mov", ".m4v", ".webm")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".webp")
SKIP_PREFIXES = ("output", "slide_", "thumb", "card_", "voice", "seg_", "pin")


def build_path(name):
    os.makedirs(BUILD_DIR, exist_ok=True)
    return os.path.join(BUILD_DIR, name)


def run(cmd):
    print("+", " ".join(str(c) for c in cmd[:6]), "..." if len(cmd) > 6 else "")
    subprocess.run(cmd, check=True)


# ---------------------------------------------------------------- fonts --

def _font_file(*names):
    for n in names:
        for base in ("/usr/share/fonts/opentype/inter", "/usr/share/fonts/truetype/inter",
                     "/usr/share/fonts/truetype/dejavu"):
            p = os.path.join(base, n)
            if os.path.exists(p):
                return p
    raise FileNotFoundError(f"None of the fonts {names} are installed")


FONT_BOLD = _font_file("Inter-Bold.otf", "Inter-Bold.ttf", "DejaVuSans-Bold.ttf")
FONT_BLACK = _font_file("Inter-ExtraBold.otf", "Inter-Black.otf", "Inter-Bold.otf", "DejaVuSans-Bold.ttf")
FONT_SEMI = _font_file("Inter-SemiBold.otf", "Inter-Bold.otf", "DejaVuSans-Bold.ttf")
FONT_REG = _font_file("Inter-Medium.otf", "Inter-Regular.otf", "DejaVuSans.ttf")


def font(path, size):
    return ImageFont.truetype(path, size)


# ----------------------------------------------------------------- text --

def clean_text(raw):
    text = BeautifulSoup(raw or "", "html.parser").get_text(" ", strip=True)
    replacements = {
        "‘": "'", "’": "'", "“": '"', "”": '"',
        "–": "-", "—": "-", " ": " ", "…": "...",
    }
    for k, v in replacements.items():
        text = text.replace(k, v)
    return re.sub(r"\s+", " ", text).strip()


def sentences(text):
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text or "") if s.strip()]


def trim_to_sentences(text, max_chars):
    """Cut text at a sentence boundary so narration never stops mid-thought."""
    out = ""
    for s in sentences(text):
        if len(out) + len(s) + 1 > max_chars:
            break
        out = (out + " " + s).strip()
    if not out:
        out = text[:max_chars].rsplit(" ", 1)[0].rstrip(",;:") + "."
    return out


def wrap_px(text, fnt, max_w, max_lines, balance=True):
    """Wrap by measured pixel width, balance the lines, and end cut text with an ellipsis."""
    words = (text or "").split()
    if not words:
        return []
    lines, cur = [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if fnt.getlength(t) <= max_w or not cur:
            cur = t
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and fnt.getlength(last + "…") > max_w:
            last = last.rsplit(" ", 1)[0] if " " in last else last[:-1]
        lines[-1] = last.rstrip(",;:-") + "…"
        return lines
    # Balance: avoid a lonely last word by narrowing the width until line count would grow.
    if balance and len(lines) > 1:
        lo, best = max_w * 0.55, lines
        w = max_w
        while w > lo:
            w -= 20
            trial = wrap_px(text, fnt, w, 99, balance=False)
            if len(trial) > len(lines):
                break
            best = trial
        lines = best
    return lines


def _draw_lines(layer, x, y, lines, fnt, fill, line_h, stroke=2):
    d = ImageDraw.Draw(layer)
    for ln in lines:
        d.text((x, y), ln, font=fnt, fill=fill, stroke_width=stroke, stroke_fill=(0, 0, 0, 150))
        y += line_h
    return y


def _shadow(text_layer, radius=10, alpha=0.85):
    """Soft drop shadow built from the text's own alpha channel."""
    a = text_layer.split()[3].filter(ImageFilter.GaussianBlur(radius))
    a = a.point(lambda v: int(v * alpha))
    sh = Image.new("RGBA", text_layer.size, (0, 0, 0, 255))
    sh.putalpha(a)
    return sh


def _bottom_gradient(size, height, max_alpha=225, ramp=0.55, power=1.25, color=(5, 8, 16)):
    """Dark fade at the bottom of the frame. It reaches full strength `ramp` of
    the way down, so the text sits on a consistently dark area even when the
    footage behind it is white."""
    w, h = size
    height = min(height, h)
    g = Image.new("L", (1, height))
    for y in range(height):
        f = min(1.0, (y / (height - 1)) / ramp)
        g.putpixel((0, y), int(max_alpha * f ** power))
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    layer.paste(Image.new("RGBA", (w, height), color + (255,)), (0, h - height), g.resize((w, height)))
    return layer


# ---------------------------------------------------- overlay designs --

def lower_third_16x9(label, heading, key, accent, out):
    """Option A: gradient lower-third for 1920x1080 long videos."""
    W, H = 1920, 1080
    ft, fh, fk = font(FONT_BOLD, 26), font(FONT_BOLD, 58), font(FONT_REG, 34)
    max_w = 1400
    h_lines = wrap_px(heading, fh, max_w, 2)
    k_lines = wrap_px(key, fk, max_w, 2) if key else []
    lh_h, lh_k = 70, 46
    block = 44 + len(h_lines) * lh_h + (18 + len(k_lines) * lh_k if k_lines else 0)
    x, y = 120, H - 92 - block
    base = _bottom_gradient((W, H), H - y + 230, max_alpha=215, ramp=0.5)
    text = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(text)
    d.rounded_rectangle([x, y + 4, x + 6, y + block - 8], radius=3, fill=accent)
    tx = x + 30
    if label:
        d.text((tx, y), label.upper(), font=ft, fill=accent, stroke_width=1, stroke_fill=(0, 0, 0, 160))
    y += 44
    y = _draw_lines(text, tx, y, h_lines, fh, (255, 255, 255, 255), lh_h)
    if k_lines:
        _draw_lines(text, tx, y + 18, k_lines, fk, (232, 238, 245, 255), lh_k)
    img = Image.alpha_composite(base, _shadow(text))
    img = Image.alpha_composite(img, text)
    img.save(out)
    return out


SHORT_SAFE_BOTTOM = 1540  # keep text above the Shorts title/channel area
SHORT_MAX_W = 860         # keep clear of the like/comment buttons on the right


def lower_third_9x16(label, heading, sub, accent, out, heading_size=66, sub_size=44,
                     heading_lines=4, sub_lines=3, sub_color=None):
    """Option A adapted to 1080x1920 Shorts, sitting inside the safe area."""
    W, H = 1080, 1920
    ft, fh, fs = font(FONT_BOLD, 32), font(FONT_BLACK, heading_size), font(FONT_SEMI, sub_size)
    h_lines = wrap_px(heading, fh, SHORT_MAX_W, heading_lines) if heading else []
    s_lines = wrap_px(sub, fs, SHORT_MAX_W, sub_lines) if sub else []
    lh_h, lh_s = int(heading_size * 1.2), int(sub_size * 1.3)
    block = 52 + len(h_lines) * lh_h + (22 + len(s_lines) * lh_s if s_lines else 0)
    x, y = 70, SHORT_SAFE_BOTTOM - block
    base = _bottom_gradient((W, H), H - y + 300, max_alpha=215, ramp=0.45)
    text = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(text)
    d.rounded_rectangle([x, y + 4, x + 7, y + block - 8], radius=3, fill=accent)
    tx = x + 32
    if label:
        d.text((tx, y), label.upper(), font=ft, fill=accent, stroke_width=1, stroke_fill=(0, 0, 0, 160))
    y += 52
    y = _draw_lines(text, tx, y, h_lines, fh, (255, 255, 255, 255), lh_h, stroke=3)
    if s_lines:
        _draw_lines(text, tx, y + 22, s_lines, fs, sub_color or (232, 238, 245, 255), lh_s)
    img = Image.alpha_composite(base, _shadow(text, radius=12))
    img = Image.alpha_composite(img, text)
    img.save(out)
    return out


def make_thumbnail(bg_path, title, label, accent, out):
    """1280x720 thumbnail: photo, left-side shade, big title."""
    W, H = 1280, 720
    bg = Image.open(bg_path).convert("RGB")
    r = max(W / bg.width, H / bg.height)
    bg = bg.resize((int(bg.width * r) + 1, int(bg.height * r) + 1), Image.LANCZOS)
    left, top = (bg.width - W) // 2, (bg.height - H) // 2
    img = bg.crop((left, top, left + W, top + H)).convert("RGBA")
    gw = 900
    g = Image.new("L", (gw, 1))
    for xx in range(gw):
        g.putpixel((xx, 0), int(225 * (1 - xx / (gw - 1)) ** 1.1))
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shade.paste(Image.new("RGBA", (gw, H), (5, 8, 16, 255)), (0, 0), g.resize((gw, H)))
    img = Image.alpha_composite(img, shade)
    text = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(text)
    size = 84
    while size > 52:
        ft = font(FONT_BLACK, size)
        lines = wrap_px(title, ft, 700, 4)
        if not lines[-1].endswith("…") and len(lines) * size * 1.12 < 470:
            break
        size -= 6
    lh = int(size * 1.12)
    y = (H - (len(lines) * lh + 70)) // 2
    lf = font(FONT_BOLD, 28)
    lw = lf.getlength(label.upper())
    d.rounded_rectangle([60, y, 60 + lw + 36, y + 46], radius=8, fill=accent)
    d.text((78, y + 8), label.upper(), font=lf, fill=(5, 8, 16, 255))
    y += 70
    _draw_lines(text, 60, y, lines, ft, (255, 255, 255, 255), lh, stroke=3)
    img = Image.alpha_composite(img, _shadow(text, radius=8))
    img = Image.alpha_composite(img, text).convert("RGB")
    img.save(out, quality=92)
    return out


# ------------------------------------------------------------ b-roll --

def probe(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
         "stream=width,height:format=duration", "-of", "json", path], text=True)
    j = json.loads(out)
    st = (j.get("streams") or [{}])[0]
    return int(st.get("width", 0)), int(st.get("height", 0)), float(j.get("format", {}).get("duration") or 0)


def audio_duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", path], text=True).strip()
    return float(out)


def find_media():
    """Every clip and still image committed to the repo, with orientation."""
    media, seen = [], set()
    for folder in MEDIA_DIRS:
        if not os.path.isdir(folder):
            continue
        for fname in sorted(os.listdir(folder)):
            low = fname.lower()
            path = os.path.normpath(os.path.join(folder, fname))
            if path in seen or low.startswith(SKIP_PREFIXES) or not os.path.isfile(path):
                continue
            if low.endswith(VIDEO_EXT):
                kind = "clip"
            elif low.endswith(IMAGE_EXT):
                kind = "still"
            else:
                continue
            try:
                w, h, dur = probe(path)
            except Exception as e:  # unreadable file: skip it, never fail the run
                print("Skipping media", path, e)
                continue
            if not w or not h or (kind == "still" and min(w, h) < 600):
                continue
            seen.add(path)
            media.append({"path": path, "kind": kind, "w": w, "h": h,
                          "dur": dur if kind == "clip" else 0.0,
                          "portrait": h > w})
    if not media:
        raise RuntimeError("No b-roll clips or images found in the repo.")
    print(f"B-roll pool: {sum(m['kind']=='clip' for m in media)} clips, "
          f"{sum(m['kind']=='still' for m in media)} stills")
    return media


def _segment_filter(m, W, H, L, move):
    """ffmpeg filter that turns one media item into a W x H segment of L seconds."""
    target_portrait = H > W
    same_shape = m["portrait"] == target_portrait
    frames = int(round(L * FPS))
    if m["kind"] == "still":
        if m.get("fit"):
            # Show the whole image (e.g. a Pinterest pin) on a blurred copy of itself.
            box_w, box_h = int(W * 0.78), int(H * 0.6)
            return (f"split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                    f"gblur=sigma=40,eq=brightness=-0.12[bg];"
                    f"[b]scale={box_w}:{box_h}:force_original_aspect_ratio=decrease[fg];"
                    f"[bg][fg]overlay=(W-w)/2:{int(H * 0.05)},setsar=1,fps={FPS},format=yuv420p")
        # Slow pan (Ken Burns style) over a slightly enlarged still.
        if target_portrait and not m["portrait"]:
            sw, sh = -2, int(H * 1.05)
        else:
            sw, sh = int(W * 1.14), -2
        # Gentle movement: at most ~5% of the frame width per second either way.
        ax = f"min((iw-{W})/2,{int(W * 0.05 * L / 2)})"
        ay = f"min((ih-{H})/2,{int(H * 0.05 * L / 2)})"
        dx_expr = {"lr": f"(iw-{W})/2+{ax}*(2*n/{frames}-1)", "rl": f"(iw-{W})/2-{ax}*(2*n/{frames}-1)"}
        dy_expr = {"ud": f"(ih-{H})/2+{ay}*(2*n/{frames}-1)", "du": f"(ih-{H})/2-{ay}*(2*n/{frames}-1)"}
        x = dx_expr.get(move, f"(iw-{W})/2")
        y = dy_expr.get(move, f"(ih-{H})/2")
        return (f"scale={sw}:{sh}:flags=lanczos,scale='max(iw,{W})':'max(ih,{H})',"
                f"crop={W}:{H}:x='{x}':y='{y}',setsar=1,fps={FPS},format=yuv420p")
    if same_shape:
        return (f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
                f"setsar=1,fps={FPS},format=yuv420p")
    # Wrong orientation: show the full clip centred on a blurred, darkened copy of itself.
    if target_portrait:
        fg = f"scale={W}:-2"
    else:
        fg = f"scale=-2:{H}"
    return (f"split[a][b];[a]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},"
            f"gblur=sigma=40,eq=brightness=-0.12[bg];[b]{fg}[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1,fps={FPS},format=yuv420p")


def render_segment(m, W, H, L, out, move=None, start=None):
    move = move or random.choice(["lr", "rl", "ud", "du"] if m["kind"] == "still" else [None])
    vf = _segment_filter(m, W, H, L, move)
    if m["kind"] == "still":
        inp = ["-loop", "1", "-framerate", str(FPS), "-t", f"{L:.3f}", "-i", m["path"]]
    else:
        if start is None:
            start = random.uniform(0, max(0.0, m["dur"] - L - 0.1))
        loop = ["-stream_loop", "-1"] if m["dur"] < L + 0.05 else []
        inp = [*loop, "-ss", f"{start:.3f}", "-t", f"{L:.3f}", "-i", m["path"]]
    run(["ffmpeg", "-loglevel", "error", "-y", *inp, "-filter_complex", vf, "-an",
         "-t", f"{L:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "ultrafast", "-crf", "16",
         "-pix_fmt", "yuv420p", out])
    return out


def plan_broll(media, part_ends, W, H, fixed=None, min_len=4.5, max_len=7.0):
    """Choose a varied sequence of (media, seconds) segments.

    part_ends: times where a new text card starts, ending with the total length.
    Segment cuts are lined up so a crossfade is centred on each part boundary.
    fixed: {part_index: media} to show one specific item for a whole part
    (used for the Pinterest pin in Shorts).
    Media that matches the frame shape is preferred; the other shape is mixed
    in (about one segment in four) on a blurred fill.
    """
    fixed = fixed or {}
    target_portrait = H > W
    native = [m for m in media if m["portrait"] == target_portrait or m["kind"] == "still"]
    other = [m for m in media if m not in native]
    decks = {"n": [], "o": []}
    plan, end, last, i = [], 0.0, None, 0

    def draw(use_other):
        pool = other if use_other else native
        deck = decks["o" if use_other else "n"]
        if not deck:
            deck.extend(random.sample(pool, len(pool)))
            if len(deck) > 1 and deck[0] is last:
                deck.append(deck.pop(0))
        return deck.pop(0)

    for p, part_end in enumerate(part_ends):
        target = part_end + (FADE if p == len(part_ends) - 1 else FADE / 2)
        if p in fixed:
            seg_start = end - FADE if plan else 0.0
            plan.append((fixed[p], target - seg_start))
            end, last = target, fixed[p]
            continue
        while end < target - 0.01:
            m = draw(bool(other) and (not native or i % 4 == 3))
            seg_start = end - FADE if plan else 0.0
            L = random.uniform(min_len, max_len)
            if m["kind"] == "clip" and m["dur"] > 2.6:
                L = min(L, m["dur"] - 0.1)
            if target - (seg_start + L) < 3.0:
                L = target - seg_start
            L = max(L, FADE + 1.0)
            plan.append((m, L))
            end, last, i = seg_start + L, m, i + 1
    return plan


def xfade_chain(n_inputs, durations, first_index=0, label="bg"):
    """filter_complex text that crossfades inputs [first_index .. first_index+n)."""
    if n_inputs == 1:
        return f"[{first_index}:v]null[{label}];", durations[0]
    parts, prev, acc = [], f"[{first_index}:v]", durations[0]
    for k in range(1, n_inputs):
        out = f"[x{k}]" if k < n_inputs - 1 else f"[{label}]"
        offset = acc - FADE
        parts.append(f"{prev}[{first_index + k}:v]xfade=transition=fade:duration={FADE}:offset={offset:.3f}{out};")
        prev, acc = out, offset + durations[k]
    return "".join(parts), acc


def compose_video(segments, overlays, audio_path, total, W, H, out, music=None):
    """Crossfade the b-roll segments, fade each text overlay in and out at its
    time, add the narration (plus optional quiet music) normalised to -14 LUFS.

    segments: list of (path, seconds). overlays: list of (png, start, end).
    """
    inputs = []
    for p, _ in segments:
        inputs += ["-i", p]
    n = len(segments)
    chain, _ = xfade_chain(n, [d for _, d in segments])
    filt = [chain]
    cur = "[bg]"
    for k, (png, t0, t1) in enumerate(overlays):
        dur = max(0.5, t1 - t0)
        inputs += ["-loop", "1", "-framerate", str(FPS), "-t", f"{dur:.3f}", "-i", png]
        idx = n + k
        fd = min(0.35, dur / 4)
        filt.append(
            f"[{idx}:v]format=rgba,fade=t=in:st=0:d={fd}:alpha=1,"
            f"fade=t=out:st={dur - fd:.3f}:d={fd}:alpha=1,setpts=PTS-STARTPTS+{t0:.3f}/TB[o{k}];"
            f"{cur}[o{k}]overlay=0:0:eof_action=pass:format=auto[v{k}];")
        cur = f"[v{k}]"
    a_idx = n + len(overlays)
    inputs += ["-i", audio_path]
    if music:
        inputs += ["-stream_loop", "-1", "-i", music]
        filt.append(
            f"[{a_idx + 1}:a]volume=0.09,afade=t=in:d=1.5,afade=t=out:st={max(0, total - 2.5):.3f}:d=2.5[m];"
            f"[{a_idx}:a][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix];"
            f"[mix]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout];")
    else:
        filt.append(f"[{a_idx}:a]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout];")
    filt.append(f"{cur}format=yuv420p[vout]")
    run(["ffmpeg", "-loglevel", "error", "-y", *inputs,
         "-filter_complex", "".join(filt), "-map", "[vout]", "-map", "[aout]",
         "-t", f"{total:.3f}", "-r", str(FPS), "-c:v", "libx264", "-preset", "veryfast",
         "-crf", "20", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
         "-c:a", "aac", "-b:a", "192k", "-ar", "44100", out])
    return out


def render_broll_track(media, part_ends, W, H, fixed=None, prefix="seg"):
    plan = plan_broll(media, part_ends, W, H, fixed=fixed)
    total = part_ends[-1]
    segs = []
    for i, (m, L) in enumerate(plan):
        segs.append((render_segment(m, W, H, L, build_path(f"{prefix}_{i:02d}.mp4")), L))
    print(f"Rendered {len(segs)} b-roll segments for {total:.1f}s")
    return segs


def pick_music():
    tracks = sorted(glob.glob("music/*.mp3") + glob.glob("music/*.m4a") + glob.glob("music/*.wav"))
    return random.choice(tracks) if tracks else None


# --------------------------------------------------------------- voice --

VOICES = ["en-US-AndrewNeural", "en-US-GuyNeural", "en-US-AriaNeural"]


def _edge_tts(text, voice, path):
    subprocess.run(["edge-tts", "--voice", voice, "--text", text, "--write-media", path],
                   check=True, timeout=120)


def _offline_tts(text, path):
    # Test mode only: silent audio with a realistic speaking length.
    secs = max(1.5, len(text.split()) / 2.6)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "anullsrc=r=24000:cl=mono", "-t", f"{secs:.2f}", "-q:a", "9", path], check=True)


def synth_voices(texts, prefix="voice"):
    """Narrate every text with ONE voice so it never changes mid-video.

    If a voice keeps failing, the whole set is redone with the next voice.
    gTTS is the last resort, again for the whole set.
    """
    paths = [build_path(f"{prefix}_{i}.mp3") for i in range(len(texts))]
    if OFFLINE_TTS:
        for t, p in zip(texts, paths):
            _offline_tts(t, p)
        return paths, "offline"
    for voice in VOICES:
        try:
            for t, p in zip(texts, paths):
                for attempt in range(3):
                    try:
                        _edge_tts(t, voice, p)
                        if os.path.getsize(p) > 1000:
                            break
                    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                        if attempt == 2:
                            raise
                    time.sleep(3 * (attempt + 1))
                else:
                    raise RuntimeError("empty audio")
            print("Narration voice:", voice)
            return paths, voice
        except Exception as e:
            print(f"Voice {voice} failed ({e}); redoing all slides with the next voice")
    from gtts import gTTS
    for t, p in zip(texts, paths):
        gTTS(text=t, lang="en").save(p)
    print("Narration voice: gTTS fallback")
    return paths, "gtts"


def build_narration(paths, durations, out):
    """Join the voice files, padding each to its slide duration."""
    inputs, filt = [], []
    for i, (p, d) in enumerate(zip(paths, durations)):
        inputs += ["-i", p]
        filt.append(f"[{i}:a]aformat=sample_rates=44100:channel_layouts=stereo,"
                    f"adelay=150|150,apad=whole_dur={d:.3f},atrim=0:{d:.3f}[a{i}];")
    filt.append("".join(f"[a{i}]" for i in range(len(paths))) + f"concat=n={len(paths)}:v=0:a=1[out]")
    run(["ffmpeg", "-loglevel", "error", "-y", *inputs, "-filter_complex", "".join(filt),
         "-map", "[out]", "-c:a", "pcm_s16le", out])
    return out


# ---------------------------------------------------------------- feed --

def normalize_url(url):
    p = urlsplit((url or "").strip())
    return urlunsplit((p.scheme, p.netloc.lower(), p.path.rstrip("/") or "/", "", ""))


def fetch_feed(feed_url):
    if os.environ.get("FEED_FILE"):
        with open(os.environ["FEED_FILE"], "rb") as f:
            content = f.read()
    else:
        resp = requests.get(feed_url, timeout=30)
        resp.raise_for_status()
        content = resp.content
    root = ET.fromstring(content)
    items = []
    for item in root.findall(".//item"):
        items.append({"title": clean_text(item.findtext("title")),
                      "link": (item.findtext("link") or "").strip(),
                      "summary": clean_text(item.findtext("description"))})
    if not items:
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        for entry in root.findall(".//atom:entry", ns):
            link_el = entry.find("atom:link", ns)
            items.append({
                "title": clean_text(entry.findtext("atom:title", default="", namespaces=ns)),
                "link": (link_el.attrib.get("href", "") if link_el is not None else "").strip(),
                "summary": clean_text(entry.findtext("atom:summary", default="", namespaces=ns)
                                      or entry.findtext("atom:content", default="", namespaces=ns)),
            })
    return [i for i in items if i["link"]]


def fetch_page(url):
    if os.environ.get("PAGE_FILE"):
        with open(os.environ["PAGE_FILE"], encoding="utf-8") as f:
            return f.read()
    r = requests.get(url, timeout=25)
    r.raise_for_status()
    return r.text


# ------------------------------------------------------- topic spacing --

STOP = set("""about after again also best both from have here into just more most over
some such than that their them then there these they this what when where which while with
your guide review vs versus complete ultimate update updated how what why""".split())


def topic_words(title, brand_words=()):
    words = {w.lower() for w in re.findall(r"[A-Za-z0-9]{4,}", title or "")}
    return words - STOP - {b.lower() for b in brand_words}


def similarity(a, b):
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def load_json(path, default):
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    return default


def save_json(path, data):
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")


def choose_item(items, own_posted, kind, brand_words=(), now=None):
    """Newest feed item this format hasn't posted, and that no video (Short or
    long) has covered in the last 7 days, by URL or by a similar title."""
    now = now or dt.datetime.now(dt.timezone.utc)
    posted = {normalize_url(u) for u in own_posted}
    log = load_json(TOPIC_LOG, [])
    recent = [e for e in log
              if now - dt.datetime.fromisoformat(e["date"]) < dt.timedelta(days=TOPIC_WINDOW_DAYS)]
    recent_urls = {normalize_url(e["url"]) for e in recent}
    recent_words = [topic_words(e.get("title", ""), brand_words) for e in recent]

    fresh = [i for i in items if normalize_url(i["link"]) not in posted
             and normalize_url(i["link"]) not in recent_urls]
    if not fresh:
        raise RuntimeError(f"No {kind} candidate: every unposted page was covered in the last "
                           f"{TOPIC_WINDOW_DAYS} days.")
    scored = []
    for pos, it in enumerate(fresh):
        w = topic_words(it["title"], brand_words)
        overlap = max([similarity(w, r) for r in recent_words] or [0.0])
        if overlap < 0.4:
            print(f"Selected for {kind}: {it['title']} (max topic overlap {overlap:.2f})")
            return it
        scored.append((overlap, pos, it))
    overlap, _, it = min(scored)
    print(f"All candidates resemble a recent video; using the least similar ({overlap:.2f}): {it['title']}")
    return it


def record_topic(item, kind):
    log = load_json(TOPIC_LOG, [])
    log.append({"date": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
                "kind": kind, "url": normalize_url(item["link"]), "title": item["title"]})
    save_json(TOPIC_LOG, log[-200:])


# -------------------------------------------------------------- youtube --

def youtube_client():
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build

    creds = Credentials(
        token=None,
        refresh_token=os.environ["YT_REFRESH_TOKEN"],
        token_uri="https://oauth2.googleapis.com/token",
        client_id=os.environ["YT_CLIENT_ID"],
        client_secret=os.environ["YT_CLIENT_SECRET"],
        scopes=["https://www.googleapis.com/auth/youtube.upload"],
    )
    # Fail before spending minutes on rendering if the token was revoked or expired.
    creds.refresh(Request())
    youtube = build("youtube", "v3", credentials=creds, cache_discovery=False)
    describe_account(youtube, creds.token)
    return youtube


def describe_account(youtube, access_token):
    """Log which permissions the token has and, when it may read it, which channel it signs in as."""
    try:
        info = requests.get("https://oauth2.googleapis.com/tokeninfo",
                            params={"access_token": access_token}, timeout=20).json()
        print("YouTube token OK. Granted scopes:", info.get("scope", "unknown"))
    except Exception as e:
        print("Could not read token scopes:", e)
    try:
        res = youtube.channels().list(part="snippet", mine=True).execute()
        for ch in res.get("items", []):
            print(f"Signed in as channel: {ch['snippet']['title']} ({ch['id']})")
    except Exception as e:
        print("Channel name not readable with an upload-only token; the upload log will show it.",
              str(e)[:120])


def upload(youtube, video_file, body, thumbnail=None):
    from googleapiclient.http import MediaFileUpload

    if TEST_UPLOAD:
        body = json.loads(json.dumps(body))
        body["status"]["privacyStatus"] = "private"
        body["snippet"]["title"] = ("[Test] " + body["snippet"]["title"])[:100]
        print("TEST_UPLOAD: uploading as a private test video")
    media = MediaFileUpload(video_file, mimetype="video/mp4", resumable=True, chunksize=8 * 1024 * 1024)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)
    response = None
    while response is None:
        _, response = req.next_chunk()
    vid = response["id"]
    snip = response.get("snippet", {})
    print("Uploaded video ID:", vid, "to channel:", snip.get("channelTitle"), snip.get("channelId"))
    if thumbnail:
        try:
            youtube.thumbnails().set(videoId=vid, media_body=MediaFileUpload(thumbnail, mimetype="image/jpeg")).execute()
            print("Custom thumbnail set")
        except Exception as e:  # unverified channels can't set thumbnails; the upload still counts
            print("Thumbnail not set (channel may need phone verification):", e)
    return vid


def preview_sheet(video, out="preview_sheet.jpg", count=8):
    """Contact sheet of frames across the video, for checking dry runs."""
    dur = audio_duration(video)
    w, h, _ = probe(video)
    tw = 480 if w > h else 270
    th = int(tw * h / w)
    cols = 4
    sheet = Image.new("RGB", (tw * cols, th * ((count + cols - 1) // cols)), "black")
    for i in range(count):
        t = dur * (i + 0.5) / count
        frame = build_path(f"preview_{i}.png")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-ss", f"{t:.2f}", "-i", video,
                        "-frames:v", "1", "-vf", f"scale={tw}:{th}", frame], check=True)
        sheet.paste(Image.open(frame), ((i % cols) * tw, (i // cols) * th))
    sheet.save(out, quality=80)
    if os.environ.get("PRINT_PREVIEW"):
        import base64
        with open(out, "rb") as f:
            print("PREVIEW_B64_BEGIN")
            print(base64.b64encode(f.read()).decode())
            print("PREVIEW_B64_END")
    return out

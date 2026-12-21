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
SKIP_PREFIXES = ("output", "slide_", "thumb", "card_", "voice", "seg_", "pin", "preview")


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


def make_thumbnail(bg_path, main, label, accent, out, sub=None):
    """1280x720 thumbnail: photo, strong left-side shade, a short hook in very
    large type (readable at phone size), an accent sub-line and a brand chip."""
    W, H = 1280, 720
    bg = Image.open(bg_path).convert("RGB")
    r = max(W / bg.width, H / bg.height)
    bg = bg.resize((int(bg.width * r) + 1, int(bg.height * r) + 1), Image.LANCZOS)
    left, top = (bg.width - W) // 2, (bg.height - H) // 2
    img = bg.crop((left, top, left + W, top + H)).convert("RGBA")
    gw = 1000
    g = Image.new("L", (gw, 1))
    for xx in range(gw):
        g.putpixel((xx, 0), int(240 * min(1.0, 1.35 * (1 - xx / (gw - 1))) ** 1.2))
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    shade.paste(Image.new("RGBA", (gw, H), (5, 8, 16, 255)), (0, 0), g.resize((gw, H)))
    img = Image.alpha_composite(img, shade)
    text = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(text)
    max_w = 800
    size = 132
    while size > 64:
        ft = font(FONT_BLACK, size)
        lines = wrap_px(main, ft, max_w, 3)
        if not lines[-1].endswith("…") and len(lines) * size * 1.06 < 430:
            break
        size -= 6
    lh = int(size * 1.06)
    fs = font(FONT_BOLD, 46)
    s_lines = wrap_px(sub, fs, max_w, 1) if sub else []
    block = 64 + len(lines) * lh + (20 + 56 if s_lines else 0)
    y = (H - block) // 2
    lf = font(FONT_BOLD, 26)
    lw = lf.getlength(label.upper())
    d.rounded_rectangle([64, y, 64 + lw + 32, y + 42], radius=8, fill=accent)
    d.text((80, y + 7), label.upper(), font=lf, fill=(5, 8, 16, 255))
    y += 64
    y = _draw_lines(text, 60, y, lines, ft, (255, 255, 255, 255), lh, stroke=4)
    if s_lines:
        _draw_lines(text, 64, y + 20, s_lines, fs, accent, 56, stroke=2)
    img = Image.alpha_composite(img, _shadow(text, radius=10, alpha=0.95))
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
    same_shape = m["portrait"] == target_portrait or m.get("crop")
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
    native = [m for m in media if m["portrait"] == target_portrait or m["kind"] == "still" or m.get("crop")]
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


def compose_video(segments, overlays, audio_path, total, W, H, out, music=None, captions=None):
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
        # A card that starts the video is fully visible on the first frame (no fade-in).
        fade_in = f"fade=t=in:st=0:d={fd}:alpha=1," if t0 > 0.05 else ""
        filt.append(
            f"[{idx}:v]format=rgba,{fade_in}"
            f"fade=t=out:st={dur - fd:.3f}:d={fd}:alpha=1,setpts=PTS-STARTPTS+{t0:.3f}/TB[o{k}];"
            f"{cur}[o{k}]overlay=0:0:eof_action=pass:format=auto[v{k}];")
        cur = f"[v{k}]"
    a_idx = n + len(overlays)
    inputs += ["-i", audio_path]
    if music:
        inputs += ["-stream_loop", "-1", "-i", music]
        # Music sits low and ducks further while the voice speaks (sidechain compression).
        filt.append(
            f"[{a_idx}:a]aformat=channel_layouts=stereo,asplit=2[nar][key];"
            f"[{a_idx + 1}:a]aformat=sample_rates=44100:channel_layouts=stereo,volume=0.22,"
            f"afade=t=in:d=1.0,afade=t=out:st={max(0, total - 2.5):.3f}:d=2.5[m0];"
            f"[m0][key]sidechaincompress=threshold=0.015:ratio=8:attack=15:release=350[m];"
            f"[nar][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[mix];"
            f"[mix]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout];")
    else:
        filt.append(f"[{a_idx}:a]loudnorm=I=-14:TP=-1.5:LRA=11,aresample=44100[aout];")
    if captions:
        fonts = os.path.dirname(FONT_BLACK)
        filt.append(f"{cur}ass=filename={captions}:fontsdir={fonts}[vcap];")
        cur = "[vcap]"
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


def _edge_tts(text, voice, path, rate="+0%"):
    """Synthesise with edge-tts and save word timings next to the audio (for captions)."""
    import asyncio
    import edge_tts

    async def go():
        comm = edge_tts.Communicate(text, voice, rate=rate, boundary="WordBoundary")
        words = []
        with open(path, "wb") as f:
            async for chunk in comm.stream():
                if chunk["type"] == "audio":
                    f.write(chunk["data"])
                elif chunk["type"] == "WordBoundary":
                    t0 = chunk["offset"] / 1e7
                    words.append([round(t0, 3), round(t0 + chunk["duration"] / 1e7, 3), chunk["text"]])
        return words

    words = asyncio.run(asyncio.wait_for(go(), timeout=120))
    save_json(path + ".words.json", words)


def _offline_tts(text, path):
    # Test mode only: silent audio with a realistic speaking length.
    secs = max(1.5, len(text.split()) / 2.6)
    subprocess.run(["ffmpeg", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "anullsrc=r=24000:cl=mono", "-t", f"{secs:.2f}", "-q:a", "9", path], check=True)


KOKORO_URL = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"


def _kokoro(texts, paths, voice="am_michael"):
    """Open-source neural voice (Kokoro-82M, Apache-2.0) on CPU, used only if the
    edge-tts service fails. Installed and downloaded on demand (~120 MB)."""
    import sys
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "kokoro-onnx", "soundfile"], check=True)
    files = {}
    for name in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin"):
        files[name] = build_path(name)
        if not os.path.exists(files[name]):
            with requests.get(KOKORO_URL + name, timeout=300, stream=True) as r:
                r.raise_for_status()
                with open(files[name], "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
    import soundfile as sf
    from kokoro_onnx import Kokoro
    k = Kokoro(files["kokoro-v1.0.int8.onnx"], files["voices-v1.0.bin"])
    for t, p in zip(texts, paths):
        samples, sr = k.create(t, voice=voice, speed=1.0, lang="en-us")
        wav = p + ".wav"
        sf.write(wav, samples, sr)
        run(["ffmpeg", "-loglevel", "error", "-y", "-i", wav, "-b:a", "128k", p])


def synth_voices(texts, prefix="voice", rate="+0%"):
    """Narrate every text with ONE voice so it never changes mid-video.

    If a voice keeps failing, the whole set is redone with the next voice.
    gTTS is the last resort, again for the whole set.
    """
    paths = [build_path(f"{prefix}_{i}.mp3") for i in range(len(texts))]
    for p in paths:
        if os.path.exists(p + ".words.json"):
            os.remove(p + ".words.json")
    if OFFLINE_TTS:
        for t, p in zip(texts, paths):
            _offline_tts(t, p)
        return paths, "offline"
    for voice in VOICES:
        try:
            for t, p in zip(texts, paths):
                for attempt in range(3):
                    try:
                        _edge_tts(t, voice, p, rate)
                        if os.path.getsize(p) > 1000:
                            break
                    except Exception:
                        if attempt == 2:
                            raise
                    time.sleep(3 * (attempt + 1))
                else:
                    raise RuntimeError("empty audio")
            print("Narration voice:", voice)
            return paths, voice
        except Exception as e:
            print(f"Voice {voice} failed ({e}); redoing all slides with the next voice")
    try:
        _kokoro(texts, paths)
        print("Narration voice: Kokoro (open-source fallback)")
        return paths, "kokoro"
    except Exception as e:
        print("Kokoro fallback failed:", str(e)[:200])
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


# ------------------------------------------------------------ captions --

def word_times(text, audio_path):
    """[(start, end, word)] for one narrated part. Uses edge-tts word timings
    when present, otherwise spreads the words over the audio by length."""
    words = load_json(audio_path + ".words.json", None)
    if words:
        return [tuple(w) for w in words]
    toks = text.split()
    dur = audio_duration(audio_path)
    total = sum(len(t) + 1 for t in toks) or 1
    out, t = [], 0.0
    for tok in toks:
        d = dur * (len(tok) + 1) / total
        out.append((t, t + d, tok))
        t += d
    return out


def _ass_time(t):
    t = max(0.0, t)
    return f"{int(t // 3600)}:{int(t % 3600 // 60):02d}:{t % 60:05.2f}"


def _ass_color(rgb):
    r, g, b = rgb[:3]
    return f"&H00{b:02X}{g:02X}{r:02X}"


def write_captions(parts, out, W, H, accent, center_y, size=90, max_chars=16):
    """Word-by-word captions as an ASS file: 1 to 3 words at a time, the word
    being spoken in the accent colour, with a small pop as each group appears.

    parts: list of (spoken_text, audio_path, start_seconds) to caption.
    """
    head = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {W}
PlayResY: {H}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Inter ExtraBold,{size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H96000000,-1,0,0,0,100,100,0,0,1,7,3,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    hi = _ass_color(accent)
    lines = []
    for text, audio, start in parts:
        words = word_times(text, audio)
        groups, cur = [], []
        for w in words:
            cur.append(w)
            chars = sum(len(x[2]) + 1 for x in cur)
            if len(cur) == 3 or chars >= max_chars or w[2][-1:] in ".,;:?!":
                groups.append(cur)
                cur = []
        if cur:
            groups.append(cur)
        for gi, g in enumerate(groups):
            g_end = groups[gi + 1][0][0] if gi + 1 < len(groups) else g[-1][1] + 0.25
            for wi, w in enumerate(g):
                w_end = g[wi + 1][0] if wi + 1 < len(g) else g_end
                txt = " ".join((f"{{\\c{hi}}}{x[2]}{{\\c&H00FFFFFF&}}" if k == wi else x[2])
                               for k, x in enumerate(g))
                pop = r"{\fscx112\fscy112\t(0,90,\fscx100\fscy100)}" if wi == 0 else ""
                lines.append(f"Dialogue: 0,{_ass_time(start + w[0])},{_ass_time(start + w_end)},Cap,,0,0,0,,"
                             f"{{\\pos({W // 2},{center_y})}}{pop}{txt}")
    with open(out, "w", encoding="utf-8") as f:
        f.write(head + "\n".join(lines) + "\n")
    return out


# ---------------------------------------------------------------- feed --

def normalize_url(url):
    p = urlsplit((url or "").strip())
    return urlunsplit((p.scheme, p.netloc.lower(), p.path.rstrip("/") or "/", "", ""))


def salvage_feed(content):
    """Parse each <item> on its own so one broken item can't stop a run."""
    text = content.decode("utf-8", "replace")
    root = ET.Element("rss")
    channel = ET.SubElement(root, "channel")
    wrap = '<w xmlns:media="http://search.yahoo.com/mrss/" xmlns:atom="http://www.w3.org/2005/Atom" ' \
           'xmlns:content="http://purl.org/rss/1.0/modules/content/" xmlns:dc="http://purl.org/dc/elements/1.1/">'
    bad = 0
    for block in re.findall(r"<item\b.*?</item>", text, flags=re.S):
        try:
            channel.append(ET.fromstring(wrap + block + "</w>")[0])
        except ET.ParseError:
            bad += 1
    print(f"Feed salvaged: {len(channel)} items parsed, {bad} skipped")
    if not len(channel):
        raise RuntimeError("Feed has no readable items")
    return root


FEED_CACHE = "feed_cache.xml"


def fetch_feed(feed_url):
    if os.environ.get("FEED_FILE"):
        with open(os.environ["FEED_FILE"], "rb") as f:
            content = f.read()
        root = ET.fromstring(content)
    else:
        # A feed fetched mid-deploy can be cut off, and a cache can keep serving a
        # broken copy: retry with a cache-busting query, then salvage the items
        # that do parse rather than fail the run.
        content = b""
        for attempt in range(4):
            url = feed_url if attempt == 0 else f"{feed_url}?v={int(time.time())}"
            resp = requests.get(url, timeout=30, headers={"Cache-Control": "no-cache"})
            resp.raise_for_status()
            content = resp.content
            try:
                root = ET.fromstring(content)
                with open(FEED_CACHE, "wb") as f:
                    f.write(content)
                break
            except ET.ParseError as e:
                if attempt == 0:
                    title = re.search(rb"<title[^>]*>(.*?)</title>", content, flags=re.S | re.I)
                    print(f"Feed response: HTTP {resp.status_code}, {resp.headers.get('content-type')}, "
                          f"{len(content)} bytes, page title {title.group(1)[:120] if title else None}")
                    lines = content.decode("utf-8", "replace").splitlines()
                    line = e.position[0]
                    print("Feed not valid XML:", e)
                    for n in range(max(1, line - 2), min(len(lines), line + 1) + 1):
                        print(f"  {n}: {lines[n - 1][:160]}")
                if attempt < 3:
                    print("Retrying the feed in 60s")
                    time.sleep(60)
        else:
            try:
                root = salvage_feed(content)
            except RuntimeError:
                # The host sometimes answers runners with an HTML page instead of the
                # feed for several minutes. Use the last good copy (restored by the
                # workflow's cache step) rather than skip the day.
                if not os.path.exists(FEED_CACHE):
                    raise
                print(f"Using the cached feed from {dt.datetime.fromtimestamp(os.path.getmtime(FEED_CACHE), dt.timezone.utc):%Y-%m-%d %H:%M} UTC")
                with open(FEED_CACHE, "rb") as f:
                    root = ET.fromstring(f.read())
    items = []
    media_ns = "{http://search.yahoo.com/mrss/}content"
    for item in root.findall(".//item"):
        img = item.find(media_ns)
        if img is None:
            img = item.find("enclosure")
        items.append({"title": clean_text(item.findtext("title")),
                      "link": (item.findtext("link") or "").strip(),
                      "summary": clean_text(item.findtext("description")),
                      "image": (img.attrib.get("url", "") if img is not None else "").strip()})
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
    items = [i for i in items if i["link"]]
    # Drop the site-wide tagline sentences that end many summaries.
    counts = {}
    for i in items:
        for snt in set(sentences(i["summary"])):
            counts[snt] = counts.get(snt, 0) + 1
    for i in items:
        kept = [snt for snt in sentences(i["summary"]) if counts[snt] < 3 or len(items) < 6]
        i["summary"] = " ".join(kept) or i["summary"]
    return items


def fetch_page(url):
    if os.environ.get("PAGE_FILE"):
        with open(os.environ["PAGE_FILE"], encoding="utf-8") as f:
            return f.read()
    r = requests.get(url, timeout=25)
    r.raise_for_status()
    return r.content.decode("utf-8", "replace")  # the sites send no charset; never guess Latin-1


# ---------------------------------------------------------- page facts --

# Headings whose sections are link lists, sourcing notes or boilerplate, not content.
SKIP_HEADINGS = ["related", "table of contents", "faq", "frequently asked", "comment", "share",
                 "newsletter", "about the author", "source", "reference", "methodology", "disclosure",
                 "does not claim", "read the complete", "continue", "compare addresses",
                 "other ", "head-to-head comparisons with", "how we ", "evidence standard",
                 "where to continue", "official manufacturer", "last updated", "changelog", "questions"]
BOILER = re.compile(r"\b(checked|opened|read on|did not|documentation|verify|re-?check(ed)?|cookie|click|"
                    r"this page|this guide|this dossier|this tool|we|our|log in|sign up for|newsletter|"
                    r"frame the decision|sources?|reviewed|evidence|observations?|independent results|commission|"
                    r"affiliate|fake review|winner|researched|provider tutorial|confirm the exact|before subscribing|"
                    r"runbook|start-to-finish|checkbox|stored only in this browser|value only the period|"
                    r"framework|operationally relevant|must be reproduced|"
                    r"\d{1,2} (january|february|march|april|may|june|july|august|september|october|november|"
                    r"december) 20\d\d)\b", re.I)
POINT_SKIP = [h for h in SKIP_HEADINGS if h not in ("faq", "frequently asked", "questions")]
UNITS = re.compile(r"(\$|€|£|₹|%|\b\d+(\.\d+)?\s?(gb|tb|mb|w|wh|kwh|mah|v|hz|kg|g|days?|months?|"
                   r"years?|hours?|mo|yr|sites?|visits?)\b)", re.I)


def page_soup(url):
    try:
        soup = BeautifulSoup(fetch_page(url), "html.parser")
    except Exception as e:
        print("Page fetch failed:", e)
        return None, None
    main = soup.find("main") or soup.find("article") or soup.body
    for junk in (main.find_all(["nav", "footer", "aside", "form", "script", "style"]) if main else []):
        junk.decompose()
    return soup, main


def skip_heading(text):
    low = text.lower()
    return len(text) < 4 or any(s in low for s in SKIP_HEADINGS)


def _section_text(head, stop, scope, max_chars):
    parts = []
    for el in head.find_all_next(True):
        if el.name in stop:
            break
        if scope is not None and scope not in el.parents:
            break
        if el.name in ("p", "li", "dd") and not el.find(["p", "li"]):
            txt = re.sub(r"^\d{1,2}[.)]?\s+", "", clean_text(el.get_text(" ")))
            if len(txt) > 25:
                parts.append(txt if txt[-1] in ".!?" else txt + ".")
        if len(" ".join(parts)) > max_chars:
            break
    return " ".join(parts)


def extract_sections(main, fallback_summary, max_sections=5, max_chars=420):
    """Up to max_sections {heading, body} pairs from the article (h2s, then h3s,
    then FAQ items for tool pages), skipping sourcing and link-list sections."""
    sections = []
    try:
        for level, stop in (("h2", ("h1", "h2")), ("h3", ("h1", "h2", "h3"))):
            found = []
            for head in (main.find_all(level) if main else []):
                heading = clean_text(head.get_text())
                if skip_heading(heading):
                    continue
                body = _section_text(head, stop, main, max_chars)
                if len(body) > 60:
                    found.append({"heading": heading, "body": trim_to_sentences(body, max_chars)})
                if len(found) == max_sections:
                    break
            print(f"Page outline: {len(found)} usable {level} sections")
            if len(found) > len(sections):
                sections = found
            if len(sections) >= 3:
                break
        if len(sections) < 3 and main:
            before = len(sections)
            for q in main.find_all(["summary", "dt"]):
                question = clean_text(q.get_text(" "))
                if q.name == "summary" and q.parent is not None:
                    answer = clean_text(q.parent.get_text(" ")).replace(question, "", 1)
                else:
                    dd = q.find_next_sibling("dd")
                    answer = clean_text(dd.get_text(" ")) if dd else ""
                if len(question) > 8 and len(answer) > 40 and all(question != x["heading"] for x in sections):
                    sections.append({"heading": question, "body": trim_to_sentences(answer, max_chars)})
                if len(sections) == max_sections:
                    break
            if len(sections) > before:
                sections = [x for x in sections if "frequently asked" not in x["heading"].lower()] or sections
            print(f"Page outline: {len(sections)} sections after FAQ items")
    except Exception as e:
        print("Page parse fallback:", e)
    if not sections:
        sections = [{"heading": "Key Takeaway", "body": trim_to_sentences(fallback_summary, max_chars)}]
    for sec in sections:
        print("  section:", sec["heading"])
    return sections


def _cell(el):
    t = clean_text(el.get_text(" "))
    t = re.sub(r"\s*\+?\s*Compare\s*\W?\s*Save\s*$", "", t)
    t = re.split(r" \(|; | · ", t)[0]  # keep the headline value, drop the fine print
    return t.strip(" |")


def _spec_points(main):
    """Spec grids (a short label followed by its value) become one sentence."""
    groups = {}
    for lab in main.find_all(["span", "dt"]):
        val = lab.find_next_sibling(["p", "dd", "strong"])
        if val is None:
            continue
        lt, vt = clean_text(lab.get_text(" ")), clean_text(val.get_text(" "))
        if not (2 < len(lt) < 30 and vt and len(vt) < 40 and re.search(r"\d", vt)):
            continue
        box = lab.parent.parent if len(lab.parent.find_all(recursive=False)) <= 2 else lab.parent
        groups.setdefault(id(box), []).append(f"{lt.lower()} {vt}")
    for pairs in groups.values():
        if len(pairs) >= 2:
            text = "; ".join(pairs[:4])
            return [{"text": text[0].upper() + text[1:] + ".", "heading": "Key specs", "section": "Key specs",
                     "table": True}]
    return []


def _table_points(table, heading):
    rows = [r for r in table.find_all("tr")]
    if len(rows) < 2:
        return []
    header = [_cell(c).rstrip(".") for c in rows[0].find_all(["th", "td"])]
    out = []
    for r in rows[1:]:
        cells = [_cell(c).rstrip(".") for c in r.find_all(["th", "td"])]
        if len(cells) < 2 or not cells[0] or len(cells) != len(header):
            continue
        if len(cells) == 2:
            text = f"{cells[0]}: {cells[1]}."
        else:
            text = f"{cells[0]}: " + "; ".join(f"{h} {v}" for h, v in zip(header[1:], cells[1:]) if v and h) + "."
        out.append({"text": text, "heading": cells[0], "section": heading, "table": True})
    return out


def extract_points(main, summary, n=3, max_chars=170):
    """The n most concrete statements on the page (prices, specs, limits, counts),
    in page order, each from a different section where possible. Each is
    {text, heading} where heading is a short label for the on-screen card."""
    cands, heading, pos = [], "", 0
    if main is not None:
        specs = _spec_points(main)
        for el in main.find_all(["h2", "h3", "p", "li", "dd", "table"]):
            if el.name in ("h2", "h3"):
                heading = clean_text(el.get_text(" "))
                continue
            if heading and any(x in heading.lower() for x in POINT_SKIP):
                continue
            is_spec = el.name == "dd" or (el.name == "p" and el.find_previous_sibling(["span", "dt"]) is not None)
            if is_spec and specs:
                units, specs = specs, []  # the spec grid, once, where it sits on the page
            elif is_spec:
                continue
            elif el.name == "table":
                units = _table_points(el, heading)
            elif el.find(["p", "li", "table"]) or el.find_parent("table") or el.find_parent("a"):
                continue
            else:
                t = re.sub(r"^0?\d{1,2}[.)]?\s+(?=[A-Z])", "", clean_text(el.get_text(" ")))
                t = re.sub(r"\s+([.,;:!?])", r"\1", t)
                t = re.sub(r"^[^\w$€£₹(]+", "", t)  # leading ticks, bullets and arrows
                units = [{"text": t, "heading": heading, "section": heading, "table": False}]
            for u in units:
                t = u["text"]
                if len(t) < 35:
                    continue
                if len(t) > max_chars and u["table"]:
                    continue
                if len(t) > max_chars:
                    # Keep whole sentences only; never cut one off mid-way.
                    whole = ""
                    for snt in sentences(t):
                        if len(whole) + len(snt) + 1 > max_chars:
                            break
                        whole = (whole + " " + snt).strip()
                    if len(whole) < 35:
                        continue
                    t = whole
                score = 0
                score += 3 if re.search(r"\d", t) else 0
                score += 2 if UNITS.search(t) else 0
                score += 1 if 60 <= len(t) <= 160 else 0
                score += 1 if re.search(r"\b(cheaper|more|less|only|up to|renews?|limit|includes?|"
                                        r"free|extra|fee|longer|faster|cost)\b", t, re.I) else 0
                score += 1 if u["table"] else 0
                score += 1 if re.search(r"[$€£₹]\s?\d", t) else 0
                score -= 2 if "×" in t else 0
                score -= 4 if "→" in t else 0
                score -= 3 if re.match(r"(yes|no)\b", t, re.I) else 0
                score -= 6 if BOILER.search(t) else 0
                if similarity(set(t.lower().split()), set(summary.lower().split())) > 0.5:
                    score -= 4
                pos += 1
                cands.append({**u, "text": t if t[-1] in ".!?" else t + ".", "score": score, "pos": pos})
    # Concrete points (numbers, units) first; plain statements only fill the gaps.
    cands = [c for c in cands if c["score"] >= 1]
    picked, used_sections = [], []
    # Words in most candidates (product names in a comparison) say nothing about overlap.
    df = {}
    for c in cands:
        for w in set(c["text"].lower().split()):
            df[w] = df.get(w, 0) + 1
    common = {w for w, k in df.items() if k > max(2, len(cands) * 0.3)}

    def bag(text):
        return set(text.lower().split()) - common

    def nums(text):
        found = {x.rstrip(".,").removesuffix(".00") for x in re.findall(r"(?<![A-Za-z\d])\d[\d.,]*", text)}
        return {x for x in found if not any(x in w for w in common)}

    for c in sorted(cands, key=lambda c: (-min(c["score"], 5), c["pos"])):
        if len(picked) == n:
            break
        if list(used_sections).count(c["section"]) >= 2:
            continue
        if any(similarity(bag(c["text"]), bag(p["text"])) > 0.5 for p in picked):
            continue
        if any(len(nums(c["text"]) & nums(p["text"])) >= 2 for p in picked):
            continue
        picked.append(c)
        used_sections.append(c["section"])
    picked.sort(key=lambda c: c["pos"])
    if len(picked) < 2:  # thin page: fall back to the summary's own sentences
        facts = [x for x in sentences(summary) if len(x) > 30 and not BOILER.search(x)][:n] \
            or [x for x in sentences(summary) if len(x) > 30][:1]
        picked = [{"text": f, "heading": "Quick fact"} for f in facts] or [{"text": summary[:170], "heading": "Quick fact"}]
    used_labels = set()
    for c in picked:
        label = c.get("heading") or "At a glance"
        if c.get("table") is False or len(label) > 60 or skip_heading(label):
            label = c.get("section") or label
        if re.search(r"frequently asked|questions\b", label, re.I):
            label = "Good to know"
        label = label if 3 <= len(label) <= 70 else "At a glance"
        if GENERIC_LABEL.search(label) or len(label) > 34:
            label = point_label(c["text"])
            if label in used_labels:
                label = next(x for x in ("Worth knowing", "One more thing", "Also check") if x not in used_labels)
        used_labels.add(label)
        c["heading"] = label
        print("  point:", c["heading"], "->", c["text"])
    return [{"text": c["text"], "heading": c["heading"]} for c in picked]


# Section names that say nothing on screen ("At a glance", "The short answer") give way to
# a label built from the point itself.
GENERIC_LABEL = re.compile(r"^(at a glance|good to know|quick fact|the short answer|overview|summary|"
                           r"key takeaways?|in short|evaluating\b|what credible|what (you|to) need to know|"
                           r"this is a\b|tl;?dr)", re.I)
POINT_LABELS = [
    (r"\brenew", "The renewal price"), (r"\brefund|money-back", "Refunds"),
    (r"\bmigrat|transfer", "Moving your site"), (r"\b(backups?|restores?)\b", "Backups"),
    (r"\b(2fa|password|firewall|malware|security|ssl|tls|https|certificates?)\b", "Security"),
    (r"\b(dns|mx|spf|dkim|dmarc|nameserver)", "DNS and email"),
    (r"\b(data cent(er|re)s?|region|location|km away|latency)\b", "Server location"),
    (r"\b(wordpress|php|plugins?|themes?)\b", "WordPress"),
    (r"\b(plugs?|sockets?|volts?|voltage|\d+\s?v|\d+\s?hz)\b", "Plugs and voltage"),
    (r"\b(esims?|sims?|roaming)\b", "Phone and SIM"),
    (r"\b(\d[\d,.]*\s?k?wh|watts?|capacity|battery|charg\w*)\b", "Power"),
    (r"\b(customs|duty|duties|tax|taxes)\b", "Taxes and duties"),
    (r"[$€£₹]\s?\d|\b(price|cost|fee|paid|cheaper)\b", "The price"),
]


def point_label(text):
    """Short on-screen label for a point: its own 'Label:' prefix, else its topic."""
    m = re.match(r"^([A-Z][^:;.]{2,28}):\s", text)
    if m:
        return m.group(1)
    for pat, label in POINT_LABELS:
        if re.search(pat, text, re.I):
            return label
    return "Worth knowing"


def spoken(text):
    """Text as it should be read aloud (currency and unit shorthand expanded)."""
    t = text.replace("US$", "$").replace("×", " times ").replace("–", " to ").replace("~", "about ")
    t = re.sub(r"/mo\b\.?", " a month", t)
    t = re.sub(r"/month\b", " a month", t)
    t = re.sub(r"/yr\b|/year\b", " a year", t)
    t = re.sub(r"(\d)\+", r"\1 plus", t)
    t = re.sub(r"(\d)\.00\b", r"\1", t)
    t = re.sub(r"(\d)\s?-\s?(\d)", r"\1 to \2", t)
    for unit, word in (("kWh", "kilowatt-hours"), ("Wh", "watt-hours"), ("W", "watts"), ("kg", "kilograms"),
                       ("h", "hours"), ("min", "minutes"), ("GB", "gigabytes"), ("TB", "terabytes"),
                       ("mAh", "milliamp-hours"), ("Hz", "hertz"), ("V", "volts")):
        t = re.sub(rf"(\d)\s?{unit}\b", rf"\1 {word}", t)
    t = re.sub(r"₹\s?(\d[\d,.]*)", r"\1 rupees", t)
    t = re.sub(r";\s*Notes? ", "; ", t)
    t = t.replace(" · ", ". ").replace(" | ", ", ").replace("; ", ". ")
    return re.sub(r"\s+", " ", t).strip()


# ------------------------------------------------------------ topic copy --

def _fill(template, groups, n):
    if not template:
        return ""
    text = template.format(n=n, **groups)
    return text.replace("1 things", "one thing").replace("0 things", "a few things")


def fix_brand(title, url, page_text):
    """Put back a brand the feed title leaves out ("Explorer 600 Plus" becomes
    "Jackery Explorer 600 Plus"), using the URL slug and the page's own casing."""
    slug = [w for w in re.split(r"[-_]", url.split("?")[0].rstrip("/").rsplit("/", 1)[-1]) if w]
    low = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", title)]
    first = next((i for i, w in enumerate(slug) if w.lower() in low), None)
    if not first or first > 3:
        return title
    m = re.search(r"\b" + r"[\s-]+".join(re.escape(w) for w in slug[:first + 1]) + r"\b", page_text or "", re.I)
    if not m:
        return title
    prefix = m.group(0)[: len(m.group(0)) - len(slug[first])]
    if prefix.strip().lower() in title.lower():
        return title
    return re.sub(r"\b" + re.escape(slug[first]), lambda mm: prefix + mm.group(0), title, count=1, flags=re.I)


def hashtag(name):
    words = re.findall(r"[A-Za-z0-9]+", name)
    if len(words) > 3 or (len(words) > 1 and any(re.search(r"\d", w) for w in words)):
        words = words[:1]
    tag = "".join(w if w.isupper() or not w.islower() else w.capitalize() for w in words)
    return "#" + tag if 2 < len(tag) <= 24 and not tag.isdigit() else ""


def soft_lower(text):
    """Lower-case ordinary capitalised words but keep acronyms and brand casing (SSL, WordPress)."""
    return " ".join(w.lower() if w[:1].isupper() and w[1:].islower() else w for w in text.split(" "))


def topic_copy(item, title, rules, n_points, default):
    """Hook line, thumbnail text and topic hashtags for a page, from the first
    rule whose URL and title patterns match. rules: list of dicts with
    path, title (regex with named groups), hook, thumb, sub, tags (group names)."""
    path = urlsplit(item["link"]).path
    for r in rules:
        if not re.search(r["path"], path):
            continue
        m = re.search(r.get("title", r"(?P<t>.+)"), title, re.I)
        if not m:
            continue
        g = {k: v.strip(" :") for k, v in m.groupdict().items() if v}
        g.setdefault("t", title)
        g.update({k + "_l": soft_lower(v) for k, v in list(g.items())})
        names = [g[k] for k in r.get("tags", []) if g.get(k)]
        tags = [hashtag(x) for x in names]
        return {"hook": _fill(r["hook"], g, n_points), "thumb": _fill(r["thumb"], g, n_points),
                "sub": _fill(r.get("sub", ""), g, n_points), "hashtags": [t for t in tags if t][:2],
                "names": names, "title": _fill(r.get("short_title", ""), g, n_points)}
    g = {"t": re.split(r"[:(]", title)[0].strip()}
    return {"hook": _fill(default["hook"], g, n_points), "thumb": _fill(default["thumb"], g, n_points),
            "sub": default.get("sub", ""), "hashtags": [], "names": [], "title": ""}


def hashtag_line(topic_tags, base):
    """Topic hashtags first (YouTube shows the first three above the title), then the channel's."""
    base = base.split()
    keep_last = [t for t in base if t.lower() == "#shorts"]
    tags = list(dict.fromkeys(topic_tags + [t for t in base if t not in keep_last]))
    return " ".join(tags[:5 - len(keep_last)] + keep_last)


def video_tags(base, title, topic):
    """Phrase tags rather than single words pulled from the title."""
    phrases = [title.lower(), re.split(r"[:(]", title)[0].strip().lower()]
    phrases += [x.lower() for x in topic.get("names", [])]
    tags, total = [], 0
    for t in dict.fromkeys(phrases + base):
        t = t.strip()
        if t and total + len(t) < 450:
            tags.append(t)
            total += len(t) + 1
    return tags[:15]


def fetch_image(url, name):
    if not url:
        return None
    try:
        r = requests.get(url, timeout=20)
    except requests.RequestException:
        return None
    if r.status_code == 200 and len(r.content) > 5000 and r.headers.get("Content-Type", "").startswith("image"):
        out = build_path(name)
        with open(out, "wb") as f:
            f.write(r.content)
        return out
    print("Pin image not available:", url, r.status_code)
    return None


# -------------------------------------------------------- pixabay b-roll --

def pick_queries(item, rules, default):
    text = (item["title"] + " " + item["link"]).lower()
    for keys, queries in rules:
        if any(k in text for k in keys):
            return queries + default
    return default


def fetch_pixabay(queries, want=4, prefix="px"):
    """Topic footage from Pixabay (free to use, no attribution needed) when
    PIXABAY_API_KEY is set. Returns media entries like find_media(); an empty
    list on any problem, so the committed clips are used instead."""
    key = os.environ.get("PIXABAY_API_KEY", "").strip()
    if not key:
        return []
    got, seen = [], set()
    for q in queries:
        if len(got) >= want:
            break
        try:
            r = requests.get("https://pixabay.com/api/videos/",
                             params={"key": key, "q": q, "per_page": 20, "safesearch": "true",
                                     "video_type": "film", "order": "popular"}, timeout=20)
            r.raise_for_status()
            hits = r.json().get("hits", [])
        except Exception as e:
            print(f"Pixabay search failed for {q!r}: {str(e)[:120]}")
            continue
        # Pixabay search is loose: keep clips whose own tags mention a word of the query.
        words = {w for w in q.lower().split() if len(w) > 3}
        hits = [h for h in hits if words & set(re.findall(r"[a-z]+", h.get("tags", "").lower()))]
        random.shuffle(hits)
        for h in hits:
            if len(got) >= want or h["id"] in seen or not 6 <= h.get("duration", 0) <= 60:
                continue
            # Smallest rendition that is still at least 1080p (4K only costs download and decode time).
            sizes = [v for v in h["videos"].values() if v.get("url") and min(v.get("width", 0), v.get("height", 0)) >= 720]
            sizes.sort(key=lambda v: (min(v["width"], v["height"]) < 1080, v["width"] * v["height"]))
            v = sizes[0] if sizes else {}
            if not v or v.get("size", 0) > 60e6:
                continue
            out = build_path(f"{prefix}_{h['id']}.mp4")
            try:
                # The Pixabay CDN answers 429 when a runner pulls clips back to back.
                for wait in (0, 4, 10, 20):
                    time.sleep(wait)
                    with requests.get(v["url"], timeout=60, stream=True) as d:
                        if d.status_code == 429 and wait < 20:
                            continue
                        d.raise_for_status()
                        with open(out, "wb") as f:
                            for chunk in d.iter_content(1 << 20):
                                f.write(chunk)
                    break
                w, hh, dur = probe(out)
            except Exception as e:
                print("Pixabay download failed:", str(e)[:120])
                continue
            seen.add(h["id"])
            # crop: fill the frame even when the shape differs (no blurred side bars)
            got.append({"path": out, "kind": "clip", "w": w, "h": hh, "dur": dur, "portrait": hh > w,
                        "crop": True, "source": "pixabay"})
            print(f"Pixabay clip {h['id']} for {q!r}: {w}x{hh}, {dur:.0f}s")
    return got


def broll_pool(stock, topical, keep_stock=3):
    """Topic clips first, with a few committed clips/stills mixed in for variety."""
    if len(topical) < 2:
        return stock
    extra = random.sample(stock, min(keep_stock, len(stock)))
    return topical + extra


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


def choose_item(items, own_posted, kind, brand_words=(), now=None, low_priority=()):
    """Newest feed item this format hasn't posted, and that no video (Short or
    long) has covered in the last 7 days, by URL or by a similar title.
    Pages whose URL path matches a low_priority regex are only used when nothing else fits."""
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
    if low_priority:
        low = [i for i in fresh if any(re.search(p, urlsplit(i["link"]).path) for p in low_priority)]
        fresh = [i for i in fresh if i not in low] + low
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
    print_image(out, "PREVIEW")
    return out


def print_image(path, tag):
    """Dry runs: print an image as base64 in the log (artifact downloads aren't always reachable)."""
    if os.environ.get("PRINT_PREVIEW") and path and os.path.exists(path):
        import base64
        with open(path, "rb") as f:
            print(f"{tag}_B64_BEGIN")
            print(base64.b64encode(f.read()).decode())
            print(f"{tag}_B64_END")

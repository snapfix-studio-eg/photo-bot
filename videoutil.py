"""Short-video edits with ffmpeg (must be installed: https://ffmpeg.org). Max 30 s, max 20 MB in and out."""
import os
import shutil
import subprocess
import tempfile

from PIL import Image

import imaging as I

MAX_SECONDS = 30
MAX_BYTES = 20 * 1024 * 1024
import re


def _find_ffmpeg():
    p = shutil.which("ffmpeg")
    if p:
        return p
    try:                      # pip install imageio-ffmpeg bundles a static ffmpeg (no apt needed)
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


FFMPEG = _find_ffmpeg()
FFPROBE = shutil.which("ffprobe")

TRIMS = {"f5": "أول 5 ثواني", "f10": "أول 10 ثواني", "f15": "أول 15 ثانية", "l5": "آخر 5 ثواني", "l10": "آخر 10 ثواني"}
SIZES = {"480": "480p (خفيف)", "720": "720p (HD)", "sq": "مربع 720×720 (قص من النص)"}


class VideoError(I.ImageError):
    """Safe-to-show Arabic message."""


def ffmpeg_available():
    return FFMPEG is not None


def probe(path):
    """Duration, size and audio flag, read from `ffmpeg -i` (works without ffprobe)."""
    try:
        r = subprocess.run([FFMPEG, "-hide_banner", "-i", path], capture_output=True, text=True, timeout=30)
        t = r.stderr
        m = re.search(r"Duration: (\d+):(\d+):(\d+\.?\d*)", t)
        dur = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
        vl = next(l for l in t.splitlines() if "Video:" in l)
        wh = re.search(r",\s*(\d{2,5})x(\d{2,5})", vl)
        w, h = int(wh.group(1)), int(wh.group(2))
        rot = re.search(r"rotation of (-?\d+(?:\.\d+)?) degrees", t)
        if rot and int(abs(float(rot.group(1)))) % 180 == 90:      # phone videos: displayed sideways
            w, h = h, w
        return {"duration": dur, "w": w, "h": h, "audio": "Audio:" in t}
    except Exception as e:
        raise VideoError("مش قادر أقرا الفيديو ده. ابعت فيديو MP4 عادي.") from e


def check(path):
    info = probe(path)
    if info["duration"] > MAX_SECONDS + 0.5:
        raise VideoError(f"الفيديو أطول من {MAX_SECONDS} ثانية. ابعت فيديو أقصر.")
    if os.path.getsize(path) > MAX_BYTES:
        raise VideoError("الفيديو أكبر من 20 ميجا. ابعت فيديو أصغر.")
    return info


def _run(args):
    try:
        r = subprocess.run([FFMPEG, "-y", "-hide_banner", "-loglevel", "error", *args],
                           capture_output=True, text=True, timeout=170)
    except subprocess.TimeoutExpired as e:
        raise VideoError("المعالجة أخدت وقت طويل. جرب فيديو أقصر.") from e
    if r.returncode != 0:
        raise VideoError("حصلت مشكلة في معالجة الفيديو. جرب فيديو تاني.")


def _encode_opts(crf=26):
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart"]


def _finish(out, args_before, info_duration):
    """Re-encode to fit MAX_BYTES if the first pass came out too big."""
    if os.path.getsize(out) <= MAX_BYTES:
        return out
    kbps = int((MAX_BYTES * 0.85 * 8) / max(info_duration, 1) / 1000) - 96
    out2 = out + ".2.mp4"
    _run(args_before + ["-c:v", "libx264", "-preset", "veryfast", "-b:v", f"{max(kbps, 150)}k",
                        "-maxrate", f"{max(kbps, 150)}k", "-bufsize", f"{max(kbps, 150) * 2}k", "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", out2])
    if os.path.getsize(out2) > MAX_BYTES:
        raise VideoError("مقدرتش أصغّر الفيديو تحت 20 ميجا.")
    return out2


def _ts(path, kind, arg=None):
    return path + f".{kind}.mp4"


def trim(src, arg):
    """arg: preset key (f5/f10/f15/l5/l10) or 'A-B' seconds."""
    info = probe(src); d = info["duration"]
    if arg in TRIMS:
        n = float(arg[1:])
        start, end = (0.0, min(n, d)) if arg[0] == "f" else (max(0.0, d - n), d)
    else:
        try:
            a, b = arg.replace("–", "-").replace("إلى", "-").split("-")
            start, end = float(a.strip()), float(b.strip())
        except Exception:
            raise VideoError("اكتب القص كده: 3-10 (يعني من ثانية 3 لثانية 10).")
        if start < 0 or end <= start or start >= d:
            raise VideoError(f"الأرقام مش مظبوطة. الفيديو مدته {d:.0f} ثانية.")
        end = min(end, d)
    out = _ts(src, "trim")
    pre = ["-ss", f"{start:.2f}", "-to", f"{end:.2f}", "-i", src]
    _run(pre + _encode_opts() + [out])
    return _finish(out, pre, end - start)


def resize(src, arg):
    if arg not in SIZES:
        raise VideoError("المقاس ده مش موجود.")
    info = probe(src)
    # never enlarge: a small video stays at its own size
    vf = {"480": "scale=-2:'min(480,ih)'", "720": "scale=-2:'min(720,ih)'",
          "sq": "crop='min(iw,ih)':'min(iw,ih)',scale='min(720,iw)':'min(720,iw)'"}[arg]
    out = _ts(src, "size" + arg)
    pre = ["-i", src, "-vf", vf]
    _run(pre + _encode_opts() + [out])
    return _finish(out, pre, info["duration"])


def caption(src, text):
    info = probe(src)
    layer = I.caption_layer((info["w"] - info["w"] % 2, info["h"] - info["h"] % 2), text)
    png = src + ".cap.png"
    layer.save(png)
    out = _ts(src, "cap")
    pre = ["-i", src, "-i", png, "-filter_complex", "overlay=0:0,format=yuv420p"]
    _run(pre + _encode_opts() + [out])
    return _finish(out, pre, info["duration"])


def compress(src):
    info = probe(src)
    out = _ts(src, "small")
    pre = ["-i", src, "-vf", "scale='min(640,iw)':-2"]
    _run(pre + ["-c:v", "libx264", "-preset", "veryfast", "-crf", "32", "-pix_fmt", "yuv420p",
                "-c:a", "aac", "-b:a", "64k", "-movflags", "+faststart", out])
    return out


def mute(src):
    out = _ts(src, "mute")
    _run(["-i", src, "-c:v", "copy", "-an", "-movflags", "+faststart", out])
    return out

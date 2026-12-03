"""Pure image functions. No Telegram code here, so they are easy to test."""
import io
import os
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

BASE = Path(__file__).parent
MODELS = BASE / "models"
FONT = BASE / "fonts" / "NotoSansArabic-Bold.ttf"
FONT_MIXED = BASE / "fonts" / "DejaVuSans-Bold.ttf"   # has Arabic + Latin; used when text has English letters or symbols

MAX_PIXELS = 25_000_000          # refuse huge inputs
MAX_UPSCALE_INPUT = {2: 1600, 4: 720}   # long side fed to the upscaler (keeps CPU/RAM sane)

MODEL_URLS = {
    "u2netp.onnx": "https://github.com/danielgatis/rembg/releases/download/v0.0.0/u2netp.onnx",
    "FSRCNN_x2.pb": "https://raw.githubusercontent.com/Saafke/FSRCNN_Tensorflow/master/models/FSRCNN_x2.pb",
    "EDSR_x4.pb": "https://raw.githubusercontent.com/Saafke/EDSR_Tensorflow/master/models/EDSR_x4.pb",
}


class ImageError(Exception):
    """Error with a message that is safe to show to the user (Arabic)."""


def ensure_model(name: str) -> Path:
    """Download a free model file on first use."""
    MODELS.mkdir(exist_ok=True)
    p = MODELS / name
    if p.exists() and p.stat().st_size > 1000:
        return p
    try:
        urllib.request.urlretrieve(MODEL_URLS[name], p)
    except Exception as e:  # network problem
        p.unlink(missing_ok=True)
        raise ImageError("مقدرتش أنزّل ملف الذكاء الاصطناعي. اتأكد من النت وجرب تاني.") from e
    return p


# ---------- load / save ----------
def load_image(data: bytes) -> Image.Image:
    try:
        im = Image.open(io.BytesIO(data))
        im.load()
    except Exception as e:
        raise ImageError("مش قادر أفتح الصورة دي. ابعتها كصورة عادية JPG أو PNG.") from e
    im = ImageOps.exif_transpose(im)
    if im.width * im.height > MAX_PIXELS:
        raise ImageError("الصورة كبيرة أوي. ابعت صورة أصغر من 25 ميجابكسل.")
    if im.width < 8 or im.height < 8:
        raise ImageError("الصورة صغيرة أوي. ابعت صورة أكبر.")
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() or "transparency" in im.info else "RGB")
    return im


def to_bytes(im: Image.Image, max_mb: float = 9.5):
    """Encode. PNG if it has transparency, else JPEG (quality lowered until it fits)."""
    buf = io.BytesIO()
    if im.mode == "RGBA" and np.asarray(im.getchannel("A")).min() < 255:
        if im.width * im.height > 12_000_000:        # keep PNG encoding fast and small
            sc = (12_000_000 / (im.width * im.height)) ** 0.5
            im = im.resize((int(im.width * sc), int(im.height * sc)), Image.LANCZOS)
        for _ in range(4):
            buf = io.BytesIO()
            im.save(buf, "PNG", compress_level=6)
            if buf.tell() <= max_mb * 1e6:
                return buf.getvalue(), "png"
            sc = max(0.3, (max_mb * 1e6 / buf.tell()) ** 0.5 * 0.9)
            im = im.resize((max(1, int(im.width * sc)), max(1, int(im.height * sc))), Image.LANCZOS)
        return buf.getvalue(), "png"
    rgb = im.convert("RGB")
    for q in (95, 90, 85, 80, 70):
        buf = io.BytesIO()
        rgb.save(buf, "JPEG", quality=q, optimize=True)
        if buf.tell() <= max_mb * 1e6:
            break
    return buf.getvalue(), "jpg"


def _split(im):
    if im.mode == "RGBA":
        return im.convert("RGB"), im.getchannel("A")
    return im, None


def _merge(rgb, alpha):
    if alpha is not None:
        rgb = rgb.convert("RGBA")
        rgb.putalpha(alpha)
    return rgb


# ---------- features ----------
_rembg_session = None


def remove_background(im: Image.Image) -> Image.Image:
    global _rembg_session
    from rembg import new_session, remove
    if _rembg_session is None:
        ensure_model("u2netp.onnx")
        os.environ["U2NET_HOME"] = str(MODELS)
        # rembg looks for ~/.u2net/u2netp.onnx; point it at our folder
        os.environ["U2NET_HOME"] = str(MODELS)
        _rembg_session = new_session("u2netp")
    rgb, _ = _split(im)
    return remove(rgb, session=_rembg_session).convert("RGBA")


RESIZE_PRESETS = {
    "half": ("نص الحجم (50%)", ("scale", 0.5)),
    "w1080": ("عرض 1080 بكسل (انستجرام)", ("width", 1080)),
    "w720": ("عرض 720 بكسل (خفيفة للواتساب)", ("width", 720)),
    "sq1080": ("مربعة 1080×1080 (قص من النص)", ("square", 1080)),
    "dbl": ("ضعف الحجم (عادي بدون ذكاء)", ("scale", 2.0)),
}


def resize(im: Image.Image, preset: str) -> Image.Image:
    if preset not in RESIZE_PRESETS:
        raise ImageError("المقاس ده مش موجود.")
    kind, v = RESIZE_PRESETS[preset][1]
    if kind == "scale":
        size = (max(1, int(im.width * v)), max(1, int(im.height * v)))
        out = im.resize(size, Image.LANCZOS)
    elif kind == "width":
        h = max(1, round(im.height * v / im.width))
        out = im.resize((v, h), Image.LANCZOS)
    else:
        out = ImageOps.fit(im, (v, v), Image.LANCZOS)
    if out.width * out.height > MAX_PIXELS:
        raise ImageError("الناتج هيبقى كبير أوي. اختار مقاس أصغر.")
    return out


def _sepia(rgb):
    a = np.asarray(rgb).astype(np.float32)
    m = np.array([[.393, .769, .189], [.349, .686, .168], [.272, .534, .131]], np.float32)
    return Image.fromarray(np.clip(a @ m.T, 0, 255).astype(np.uint8))


def _vignette(rgb):
    w, h = rgb.size
    y, x = np.ogrid[:h, :w]
    d = np.sqrt(((x - w / 2) / (w / 2)) ** 2 + ((y - h / 2) / (h / 2)) ** 2)
    mask = np.clip(1.15 - 0.55 * d ** 2, 0.25, 1)[..., None]
    return Image.fromarray((np.asarray(rgb).astype(np.float32) * mask).astype(np.uint8))


def _tint(rgb, r, g, b):
    a = np.asarray(rgb).astype(np.float32) * np.array([r, g, b], np.float32)
    return Image.fromarray(np.clip(a, 0, 255).astype(np.uint8))


def _pencil(rgb):
    g = ImageOps.grayscale(rgb)
    inv = ImageOps.invert(g).filter(ImageFilter.GaussianBlur(max(2, rgb.width // 150)))
    a = np.asarray(g).astype(np.float32); b = np.asarray(inv).astype(np.float32)
    out = np.clip(a * 255 / (255 - b + 1), 0, 255).astype(np.uint8)
    return Image.fromarray(out).convert("RGB")


FILTERS = {
    "bw": ("أبيض وأسود", lambda im: ImageOps.grayscale(im).convert("RGB")),
    "sepia": ("سيبيا (قديم)", _sepia),
    "warm": ("دافئ", lambda im: _tint(ImageEnhance.Color(im).enhance(1.15), 1.08, 1.0, 0.9)),
    "cool": ("بارد", lambda im: _tint(ImageEnhance.Color(im).enhance(1.1), 0.92, 1.0, 1.1)),
    "vivid": ("ألوان زاهية", lambda im: ImageEnhance.Contrast(ImageEnhance.Color(im).enhance(1.5)).enhance(1.1)),
    "sharp": ("وضوح أكتر", lambda im: im.filter(ImageFilter.UnsharpMask(radius=2, percent=170, threshold=2))),
    "vig": ("إطار غامق (فينيت)", _vignette),
    "pencil": ("رسم بالقلم", _pencil),
}


def apply_filter(im: Image.Image, name: str) -> Image.Image:
    if name not in FILTERS:
        raise ImageError("الفلتر ده مش موجود.")
    rgb, a = _split(im)
    return _merge(FILTERS[name][1](rgb), a)


def _shape(text: str) -> str:
    """Arabic needs joining + right-to-left. If Pillow has libraqm it does that itself."""
    from PIL import features
    if features.check("raqm"):
        return text
    import arabic_reshaper
    from bidi.algorithm import get_display
    return get_display(arabic_reshaper.reshape(text))


def _font(size, text=""):
    import re
    mixed = bool(re.search(r"[A-Za-z@()+×#&/_\\\-*%$]", text))
    path = FONT_MIXED if (mixed and FONT_MIXED.exists()) else (FONT if FONT.exists() else None)
    if path is None:
        for c in ("C:/Windows/Fonts/tahoma.ttf", "C:/Windows/Fonts/arial.ttf",
                  "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
            if os.path.exists(c):
                path = c
                break
    return ImageFont.truetype(str(path), size) if path else ImageFont.load_default()


def caption_layer(size, text):
    """Transparent RGBA layer the size of the image with a dark bar and the text at the bottom."""
    text = (text or "").strip()
    if not text:
        raise ImageError("اكتب النص اللي عايزه على الصورة.")
    if len(text) > 120:
        raise ImageError("النص طويل. خليه أقل من 120 حرف.")
    W, H = size
    fsz = max(18, min(W, H) // 12 if W > H else W // 14)
    font = _font(fsz, text)
    shaped = _shape(text)
    layer = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    while fsz > 12 and d.textlength(shaped, font=font) > W * 0.92:
        fsz = int(fsz * 0.9)
        font = _font(fsz, text)
    tw = d.textlength(shaped, font=font)
    bbox = d.textbbox((0, 0), shaped, font=font)
    th = bbox[3] - bbox[1]
    pad = fsz // 2
    y0 = H - th - pad * 3
    d.rectangle([0, y0 - pad, W, H], fill=(0, 0, 0, 150))
    d.text(((W - tw) / 2, y0 - bbox[1]), shaped, font=font, fill=(255, 255, 255, 255),
           stroke_width=max(1, fsz // 18), stroke_fill=(0, 0, 0, 255))
    return layer


def add_caption(im: Image.Image, text: str) -> Image.Image:
    rgb, a = _split(im)
    layer = caption_layer(rgb.size, text)
    out = Image.alpha_composite(rgb.convert("RGBA"), layer).convert("RGB")
    return _merge(out, a)


def add_watermark(im: Image.Image, text: str) -> Image.Image:
    """Small semi-transparent text in the bottom-right corner."""
    text = (text or "").strip()
    if not text:
        raise ImageError("اكتب النص اللي عايزه كعلامة مائية.")
    if len(text) > 40:
        raise ImageError("العلامة المائية لازم تكون أقل من 40 حرف.")
    rgb, a = _split(im)
    base = rgb.convert("RGBA")
    W, H = base.size
    fsz = max(14, min(W, H) // 20)
    font = _font(fsz, text)
    shaped = _shape(text)
    layer = Image.new("RGBA", base.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    tw = d.textlength(shaped, font=font)
    bb = d.textbbox((0, 0), shaped, font=font)
    m = fsz // 2
    x, y = W - tw - m, H - (bb[3] - bb[1]) - m * 2
    d.text((x + 2, y - bb[1] + 2), shaped, font=font, fill=(0, 0, 0, 120))
    d.text((x, y - bb[1]), shaped, font=font, fill=(255, 255, 255, 170))
    return _merge(Image.alpha_composite(base, layer).convert("RGB"), a)


def upscale(im: Image.Image, factor: int) -> Image.Image:
    """AI upscale (FSRCNN x2 / EDSR x4). Very large inputs are first shrunk so it stays fast."""
    if factor not in (2, 4):
        raise ImageError("بس 2x أو 4x.")
    import cv2
    rgb, a = _split(im)
    limit = MAX_UPSCALE_INPUT[factor]
    if max(rgb.size) > limit:
        s = limit / max(rgb.size)
        rgb = rgb.resize((max(1, int(rgb.width * s)), max(1, int(rgb.height * s))), Image.LANCZOS)
    model = ensure_model("FSRCNN_x2.pb" if factor == 2 else "EDSR_x4.pb")
    sr = cv2.dnn_superres.DnnSuperResImpl_create()
    sr.readModel(str(model))
    sr.setModel("fsrcnn" if factor == 2 else "edsr", factor)
    bgr = cv2.cvtColor(np.asarray(rgb), cv2.COLOR_RGB2BGR)
    out = _tiled_sr(sr, bgr, factor, tile=96 if factor == 4 else 256, pad=8)
    out = cv2.cvtColor(out, cv2.COLOR_BGR2RGB)
    res = Image.fromarray(out)
    if factor == 2:   # FSRCNN is soft; a light sharpen brings back crispness
        res = res.filter(ImageFilter.UnsharpMask(radius=1.2, percent=70, threshold=2))
    if a is not None:
        res = _merge(res, a.resize(res.size, Image.LANCZOS))
    return res


def _tiled_sr(sr, bgr, f, tile, pad):
    """Upscale in small overlapping tiles so RAM stays low (works on a 1-2 GB free host)."""
    h, w = bgr.shape[:2]
    out = np.zeros((h * f, w * f, 3), np.uint8)
    for y in range(0, h, tile):
        for x in range(0, w, tile):
            y0, x0 = max(0, y - pad), max(0, x - pad)
            y1, x1 = min(h, y + tile + pad), min(w, x + tile + pad)
            up = sr.upsample(np.ascontiguousarray(bgr[y0:y1, x0:x1]))
            ty, tx = (y - y0) * f, (x - x0) * f
            th, tw = min(tile, h - y) * f, min(tile, w - x) * f
            out[y * f:y * f + th, x * f:x * f + tw] = up[ty:ty + th, tx:tx + tw]
    return out


# ======================= extra tools =======================
def _arr(rgb):
    return np.asarray(rgb.convert("RGB")).astype(np.float32) / 255.0


def _img(a):
    return Image.fromarray((np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8))


def _lum(a):
    return (a[..., 0] * .299 + a[..., 1] * .587 + a[..., 2] * .114)[..., None]


def _sat(a, s):
    g = _lum(a)
    return g + (a - g) * s


def _con(a, c):
    return (a - .5) * c + .5


def _mul(a, r, g, b):
    return a * np.array([r, g, b], np.float32)


def _fade(a, lift):
    return a * (1 - lift) + lift


def _vig(a, strength=.5):
    h, w = a.shape[:2]
    y, x = np.ogrid[:h, :w]
    d = np.sqrt(((x - w / 2) / (w / 2)) ** 2 + ((y - h / 2) / (h / 2)) ** 2)
    return a * np.clip(1.1 - strength * d ** 2, .3, 1)[..., None]


def _grain(a, amt=.025):
    rng = np.random.default_rng(7)
    return a + rng.normal(0, amt, a.shape[:2])[..., None].astype(np.float32)


def _split_tone(a, shadow, high, k=.12):
    g = _lum(a)
    return a + (1 - g) * np.array(shadow, np.float32) * k + g * np.array(high, np.float32) * k


def _look_vivid(a):  return _con(_sat(a, 1.35), 1.1)
def _look_hdr(rgb):
    blur = rgb.filter(ImageFilter.GaussianBlur(max(8, rgb.width // 40)))
    a, b = _arr(rgb), _arr(blur)
    return _sat(np.clip(a + (a - b) * 0.9, 0, 1), 1.15)
def _look_warm(a):   return _sat(_mul(a, 1.07, 1.0, .9), 1.1)
def _look_cool(a):   return _sat(_mul(a, .92, 1.0, 1.1), 1.05)
def _look_film(a):   return _grain(_mul(_sat(_fade(a, .06), .88), 1.04, 1.0, .94), .02)
def _look_cine(a):   return _sat(_con(_split_tone(a, (-.8, .3, .6), (.9, .3, -.7), .35), 1.12) * .95, .95)
def _look_bw(a):     return np.repeat(_con(_lum(a), 1.3), 3, axis=2)
def _look_vintage(a):
    sep = np.dot(a, np.array([[.393, .349, .272], [.769, .686, .534], [.189, .168, .131]], np.float32))
    return _vig(_grain(_fade(a * .45 + sep * .55, .07), .02), .5)
def _look_matte(a):  return _sat(_con(_fade(a, .09), .95), .85)
def _look_golden(a): return _mul(a, 1.12, 1.03, .82) * 1.04
def _look_drama(a):  return _vig(_sat(_con(a, 1.35), .8), .55)
def _look_bright(a): return _sat(_con(a * 1.12 + .02, .95), 1.05)
def _look_moody(a):  return _split_tone(_sat(_con(a * .85, 1.1), .8), (-.3, .1, .5), (.2, .1, -.1), .2)


def _look_glow(rgb):
    a = _arr(rgb)
    b = _arr(rgb.filter(ImageFilter.GaussianBlur(max(6, rgb.width // 50))))
    return 1 - (1 - a) * (1 - b * .45)


# name: (arabic label, function, takes_pil)
LOOKS = {
    "vivid": ("ألوان زاهية (زي الموبايل)", _look_vivid, False),
    "hdr": ("HDR طبيعي", _look_hdr, True),
    "warm": ("دافئ", _look_warm, False),
    "cool": ("بارد", _look_cool, False),
    "film": ("فيلم قديم", _look_film, False),
    "cine": ("سينمائي", _look_cine, False),
    "bw": ("أبيض وأسود قوي", _look_bw, False),
    "vintage": ("فينتج", _look_vintage, False),
    "matte": ("مات باهت", _look_matte, False),
    "golden": ("غروب ذهبي", _look_golden, False),
    "drama": ("درامي", _look_drama, False),
    "glow": ("توهج ناعم", _look_glow, True),
    "bright": ("فاتح ومشرق", _look_bright, False),
    "moody": ("غامق (مودي)", _look_moody, False),
}


def apply_look(im, name):
    import grading
    if name in grading.ALL:
        rgb, a = _split(im)
        return _merge(grading.apply_preset(rgb, name), a)
    if name not in LOOKS:
        raise ImageError("الستايل ده مش موجود.")
    rgb, a = _split(im)
    _l, fn, pil = LOOKS[name]
    out = _img(fn(rgb) if pil else fn(_arr(rgb)))
    return _merge(out, a)


ADJUST = {
    "pro": "✨ تحسين احترافي (واضح)", "max": "💥 تحسين قوي جداً",
    "b+": "☀️ سطوع +", "b-": "🌑 سطوع -", "c+": "◐ تباين +", "c-": "◑ تباين -",
    "s+": "🎨 تشبع الألوان +", "s-": "⚪ تشبع الألوان -", "auto": "🪄 تحسين تلقائي خفيف",
}


def adjust(im, arg):
    if arg not in ADJUST:
        raise ImageError("الخيار ده مش موجود.")
    rgb, a = _split(im)
    if arg in ("pro", "max"):
        import grading
        return _merge(grading.enhance(rgb, 1.0 if arg == "pro" else 1.7), a)
    if arg == "auto":
        out = ImageOps.autocontrast(rgb, cutoff=1)
        out = ImageEnhance.Color(out).enhance(1.1)
    else:
        k, sign = arg[0], 1 if arg[1] == "+" else -1
        enh = {"b": ImageEnhance.Brightness, "c": ImageEnhance.Contrast, "s": ImageEnhance.Color}[k]
        step = .25 if k == "s" else .15
        out = enh(rgb).enhance(1 + sign * step)
    return _merge(out, a)


ROTATE = {"r90": "↻ لف يمين 90°", "l90": "↺ لف شمال 90°", "180": "🔄 قلب 180°",
          "fh": "↔️ اعكس يمين/شمال", "fv": "↕️ اعكس فوق/تحت"}


def rotate_flip(im, arg):
    ops = {"r90": Image.ROTATE_270, "l90": Image.ROTATE_90, "180": Image.ROTATE_180,
           "fh": Image.FLIP_LEFT_RIGHT, "fv": Image.FLIP_TOP_BOTTOM}
    if arg not in ops:
        raise ImageError("الخيار ده مش موجود.")
    return im.transpose(ops[arg])


CROPS = {"1:1": "مربع 1:1", "4:5": "بورتريه 4:5 (انستجرام)", "3:4": "3:4", "16:9": "عريض 16:9", "9:16": "طولي 9:16 (ستوري)"}


def crop_ratio(im, arg):
    if arg not in CROPS:
        raise ImageError("المقاس ده مش موجود.")
    rw, rh = (int(x) for x in arg.split(":"))
    W, H = im.size
    if W * rh > H * rw:          # too wide
        nw, nh = H * rw // rh, H
    else:
        nw, nh = W, W * rh // rw
    if nw < 1 or nh < 1:
        raise ImageError("الصورة صغيرة أوي على القص ده.")
    x, y = (W - nw) // 2, (H - nh) // 2
    return im.crop((x, y, x + nw, y + nh))


BLUR = {"blur_l": "تغبيش خفيف", "blur_s": "تغبيش قوي", "sharp_l": "حدة خفيفة", "sharp_s": "حدة قوية",
        "bgblur": "تغبيش الأطراف (تركيز على النص)"}


def blur_sharp(im, arg):
    if arg not in BLUR:
        raise ImageError("الخيار ده مش موجود.")
    rgb, a = _split(im)
    r = max(1, min(rgb.size) // 120)
    if arg == "blur_l":
        out = rgb.filter(ImageFilter.GaussianBlur(r * 1.5))
    elif arg == "blur_s":
        out = rgb.filter(ImageFilter.GaussianBlur(r * 4))
    elif arg == "sharp_l":
        out = rgb.filter(ImageFilter.UnsharpMask(radius=2, percent=120, threshold=2))
    elif arg == "sharp_s":
        out = rgb.filter(ImageFilter.UnsharpMask(radius=3, percent=250, threshold=2))
    else:  # blur the edges, keep a sharp oval in the middle
        blurred = rgb.filter(ImageFilter.GaussianBlur(r * 5))
        mask = Image.new("L", rgb.size, 0)
        w, h = rgb.size
        ImageDraw.Draw(mask).ellipse([w * .12, h * .12, w * .88, h * .88], fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(min(w, h) // 10))
        out = Image.composite(rgb, blurred, mask)
    return _merge(out, a)


FRAMES = {"white": "إطار أبيض", "black": "إطار أسود", "gold": "إطار ذهبي", "polaroid": "بولارويد", "round": "حواف دايرية"}


def add_frame(im, arg):
    if arg not in FRAMES:
        raise ImageError("الإطار ده مش موجود.")
    rgb, a = _split(im)
    t = max(8, min(rgb.size) // 25)
    if arg in ("white", "black"):
        out = ImageOps.expand(rgb, t, "white" if arg == "white" else "black")
    elif arg == "gold":
        out = ImageOps.expand(rgb, t // 3, (120, 90, 20))
        out = ImageOps.expand(out, t // 3, (230, 190, 70))
        out = ImageOps.expand(out, t // 3, (120, 90, 20))
        out = ImageOps.expand(out, t // 2, (20, 20, 20))
    elif arg == "polaroid":
        out = ImageOps.expand(rgb, (t, t, t, t * 3), "white")
    else:
        r = min(rgb.size) // 12
        mask = Image.new("L", rgb.size, 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, rgb.width - 1, rgb.height - 1], r, fill=255)
        out = rgb.convert("RGBA"); out.putalpha(mask)
        return out
    return out


IDS = {"passport": "صورة جواز/هوية (35×45 مم)", "circle": "صورة بروفايل دايرية"}


def id_photo(im, arg):
    if arg not in IDS:
        raise ImageError("الخيار ده مش موجود.")
    rgb, _ = _split(im)
    if arg == "passport":
        out = ImageOps.fit(rgb, (413, 531), Image.LANCZOS, centering=(.5, .35))
        return ImageOps.expand(out, 0)
    side = ImageOps.fit(rgb, (800, 800), Image.LANCZOS, centering=(.5, .4)).convert("RGBA")
    mask = Image.new("L", (800, 800), 0)
    ImageDraw.Draw(mask).ellipse([0, 0, 799, 799], fill=255)
    side.putalpha(mask)
    return side


CONVERT = {"jpg": "JPG", "png": "PNG", "webp": "WebP", "small": "ضغط (أصغر حجم تقريباً)"}


def convert(im, arg):
    """Returns (bytes, extension)."""
    if arg not in CONVERT:
        raise ImageError("الصيغة دي مش موجودة.")
    buf = io.BytesIO()
    if arg == "png":
        im.save(buf, "PNG", optimize=True); return buf.getvalue(), "png"
    if arg == "webp":
        im.save(buf, "WEBP", quality=90); return buf.getvalue(), "webp"
    rgb = im.convert("RGB")
    if arg == "small":
        s = 1280 / max(rgb.size)
        if s < 1:
            rgb = rgb.resize((int(rgb.width * s), int(rgb.height * s)), Image.LANCZOS)
        rgb.save(buf, "JPEG", quality=68, optimize=True)
    else:
        rgb.save(buf, "JPEG", quality=95, optimize=True)
    return buf.getvalue(), "jpg"

"""Lightroom / iPhone style grading: tone curves, split toning, clarity, denoise, sharpening.
Pure numpy + Pillow (cv2 is used for denoise when it is installed)."""
import numpy as np
from PIL import Image, ImageFilter

MAX_SIDE = 2048   # grade at most this many pixels on the long side (RAM on a 512 MB host)


# ---------- helpers ----------
def _arr(im):
    return np.asarray(im.convert("RGB")).astype(np.float32) / 255.0


def _img(a):
    return Image.fromarray((np.clip(a, 0, 1) * 255 + 0.5).astype(np.uint8))


def lum(a):
    return (a[..., 0] * .2126 + a[..., 1] * .7152 + a[..., 2] * .0722)[..., None]


def _blur(a, radius):
    """Gaussian blur of a float array (H,W,C) in [0,1], via Pillow per channel."""
    chans = []
    for c in range(a.shape[2]):
        ch = Image.fromarray((np.clip(a[..., c], 0, 1) * 255 + .5).astype(np.uint8))
        chans.append(np.asarray(ch.filter(ImageFilter.GaussianBlur(radius)), np.float32) / 255.0)
    return np.stack(chans, axis=2)


def curve_lut(points, n=1024):
    """Smooth monotone-ish tone curve through control points [(x,y),...] in 0..1 -> LUT of n entries."""
    xs, ys = zip(*sorted(points))
    x = np.linspace(0, 1, n)
    y = np.interp(x, xs, ys)
    k = max(3, n // 40) | 1                      # smooth the corners a little (like a spline)
    ker = np.hanning(k + 2)[1:-1]
    ker /= ker.sum()
    pad = np.pad(y, (k // 2, k // 2), mode="edge")
    y = np.convolve(pad, ker, mode="valid")
    y[0], y[-1] = ys[0], ys[-1]
    return np.clip(y, 0, 1).astype(np.float32)


def apply_curve(a, points):
    lut = curve_lut(points)
    idx = np.clip(a, 0, 1) * (len(lut) - 1)
    return np.interp(idx, np.arange(len(lut)), lut).astype(np.float32)


def sat(a, s):
    g = lum(a)
    return g + (a - g) * s


def vibrance(a, amount):
    """Boost muted colours more than already-saturated ones, and protect skin tones a bit."""
    g = lum(a)
    mx, mn = a.max(axis=2, keepdims=True), a.min(axis=2, keepdims=True)
    s = (mx - mn) / (mx + 1e-4)
    w = (1 - s) ** 1.5
    return g + (a - g) * (1 + amount * w)


def clarity(a, amount, radius_frac=.02):
    """Local contrast on mid-tones (the Lightroom 'Clarity' / 'Texture' feel)."""
    if abs(amount) < 1e-3:
        return a
    h, w = a.shape[:2]
    r = max(4, int(min(h, w) * radius_frac))
    L = lum(a)
    base = _blur(L, r)
    mid = 1 - np.abs(L * 2 - 1) ** 2 * .75       # strongest in mid-tones, gentle at extremes
    d = (L - base) * amount * mid
    return a + d                                   # same luminance offset on all channels keeps hue


def shadows_highlights(a, shadows=0., highlights=0.):
    L = lum(a)
    if shadows:
        a = a + shadows * (1 - L) ** 3 * .55 * (1 - 0.5 * L)
    if highlights:
        a = a + highlights * L ** 3 * .55
    return a


def temperature(a, temp=0., tint=0.):
    """temp>0 warmer (orange), <0 cooler (blue). tint>0 magenta, <0 green. Range about -1..1."""
    gain = np.array([1 + .22 * temp + .05 * tint, 1 - .10 * tint, 1 - .24 * temp + .05 * tint], np.float32)
    return a * gain


def split_tone(a, shadow=(0, 0, 0), high=(0, 0, 0), strength=.2, balance=0.):
    """shadow/high are RGB offsets in -1..1 (what colour to push dark/bright areas toward)."""
    L = lum(a)
    ws = np.clip(1 - (L + balance) * 1.6 + .2, 0, 1) ** 1.5
    wh = np.clip((L + balance) * 1.6 - .6, 0, 1) ** 1.5
    return a + strength * (ws * np.array(shadow, np.float32) + wh * np.array(high, np.float32))


def vignette(a, strength):
    h, w = a.shape[:2]
    y, x = np.ogrid[:h, :w]
    d = np.sqrt(((x - w / 2) / (w / 2)) ** 2 + ((y - h / 2) / (h / 2)) ** 2) / 1.414
    return a * (1 - strength * d ** 2.2)[..., None]


def grain(a, amount, seed=7):
    if amount <= 0:
        return a
    rng = np.random.default_rng(seed)
    n = rng.normal(0, amount, a.shape[:2]).astype(np.float32)
    L = lum(a)
    return a + (n * (1 - np.abs(L[..., 0] * 2 - 1) * .5))[..., None]


def sharpen(a, amount=.6, radius_frac=.0012):
    if amount <= 0:
        return a
    h, w = a.shape[:2]
    r = max(.8, min(h, w) * radius_frac)
    b = _blur(a, r)
    d = a - b
    mask = (np.abs(lum(d)) > .004).astype(np.float32)   # do not sharpen noise
    return a + d * amount * (.5 + .5 * mask)


def denoise(a, strength=1.0):
    """Chroma denoise + edge-preserving luminance smoothing."""
    h, w = a.shape[:2]
    # chroma: blur colour differences strongly (invisible loss, kills colour speckle)
    L = lum(a)
    chroma = a - L
    r = max(1.5, min(h, w) / 350) * strength * 1.6
    chroma = _blur(chroma + .5, r) - .5
    out = L + chroma
    try:
        import cv2
        u8 = (np.clip(out, 0, 1) * 255 + .5).astype(np.uint8)
        d = cv2.bilateralFilter(u8, 5, 18 * strength, 5)
        out = d.astype(np.float32) / 255.0
        # keep a bit of the original texture so it does not look plastic
        out = out * .75 + np.clip(a, 0, 1) * .25
    except Exception:
        pass
    return out


def auto_levels(a, black_pct=.5, white_pct=99.7, target_mean=.46, strength=1.0):
    L = lum(a)[..., 0]
    lo, hi = np.percentile(L[::4, ::4], [black_pct, white_pct])
    lo, hi = float(lo) * strength, 1 - (1 - float(hi)) * strength
    if hi - lo < .2:
        hi = lo + .2
    a = (a - lo) / (hi - lo)
    mean = float(np.clip(lum(a).mean(), .05, .95))
    gamma = np.log(target_mean) / np.log(mean)
    gamma = float(np.clip(gamma, .65, 1.5))
    gamma = 1 + (gamma - 1) * strength
    return np.clip(a, 0, 1) ** gamma


# ---------- the generic grade ----------
def grade(a, exposure=0., temp=0., tint=0., shadows=0., highlights=0., contrast=None, r_curve=None, g_curve=None,
          b_curve=None, clarity_amt=0., vibrance_amt=0., saturation=1., split=None, fade=0., vig=0., grain_amt=0.,
          sharpen_amt=0., bw=None, bloom=0.):
    a = np.clip(a * (2 ** exposure), 0, 1.5)
    if temp or tint:
        a = temperature(a, temp, tint)
    a = shadows_highlights(a, shadows, highlights)
    a = np.clip(a, 0, 1)
    if bw is not None:       # channel mixer to mono
        m = np.array(bw, np.float32)
        g = (a * m).sum(axis=2, keepdims=True) / m.sum()
        a = np.repeat(g, 3, axis=2)
    if contrast:
        a = apply_curve(a, contrast)
    for ch, pts in enumerate((r_curve, g_curve, b_curve)):
        if pts:
            a[..., ch] = apply_curve(a[..., ch], pts)
    if clarity_amt:
        a = clarity(a, clarity_amt)
    if bloom:                # soft glow on highlights (dreamy)
        glow = _blur(np.clip(a - .55, 0, 1), max(6, min(a.shape[:2]) // 40))
        a = 1 - (1 - a) * (1 - glow * bloom)
    if vibrance_amt:
        a = vibrance(np.clip(a, 0, 1), vibrance_amt)
    if saturation != 1:
        a = sat(a, saturation)
    if split:
        a = split_tone(a, **split)
    if fade:
        a = a * (1 - fade) + fade
    if vig:
        a = vignette(a, vig)
    a = np.clip(a, 0, 1)
    if sharpen_amt:
        a = sharpen(a, sharpen_amt)
    if grain_amt:
        a = grain(a, grain_amt)
    return np.clip(a, 0, 1)


# S-curves (x,y) control points
S_SOFT = [(0, 0), (.25, .22), (.5, .5), (.75, .78), (1, 1)]
S_MED = [(0, 0), (.22, .17), (.5, .5), (.78, .84), (1, 1)]
S_STRONG = [(0, 0), (.18, .10), (.5, .5), (.82, .90), (1, 1)]
FADED = [(0, .07), (.25, .27), (.5, .52), (.78, .82), (1, .97)]
AIRY = [(0, .05), (.2, .27), (.5, .62), (.8, .90), (1, 1)]
MOODY = [(0, 0), (.2, .13), (.5, .42), (.8, .74), (1, .93)]

# name: (arabic label, kwargs for grade)
LIGHTROOM = {
    "lr_warmfilm": ("🎞️ فيلم دافئ", dict(exposure=.05, temp=.35, tint=.05, contrast=FADED, shadows=.25, highlights=-.25,
                                           clarity_amt=.15, saturation=.92, vibrance_amt=.2,
                                           split=dict(shadow=(.05, .02, -.05), high=(.12, .06, -.08), strength=.9),
                                           grain_amt=.018, vig=.18)),
    "lr_tealorange": ("🌊 تيل وبرتقالي", dict(contrast=S_MED, temp=.12, shadows=.1, highlights=-.1, clarity_amt=.3,
                                               saturation=1.05, vibrance_amt=.2,
                                               split=dict(shadow=(-.45, .1, .4), high=(.4, .15, -.25), strength=.45, balance=-.05),
                                               vig=.2, sharpen_amt=.4)),
    "lr_moody": ("🌑 مودي غامق", dict(exposure=-.35, contrast=MOODY, temp=-.1, shadows=.15, highlights=-.3, clarity_amt=.35,
                                       saturation=.78, vibrance_amt=.1,
                                       split=dict(shadow=(-.1, .12, .2), high=(.15, .1, -.05), strength=.7),
                                       vig=.45, grain_amt=.012)),
    "lr_airy": ("☁️ فاتح وهادي (Airy)", dict(exposure=.45, temp=.05, contrast=AIRY, shadows=.5, highlights=-.35,
                                              saturation=.92, vibrance_amt=.2,
                                              split=dict(shadow=(.04, .05, .08), high=(.06, .04, 0), strength=.6),
                                              clarity_amt=-.1, bloom=.25)),
    "lr_vivid": ("🌈 ألوان حيّة (Vivid)", dict(contrast=S_STRONG, shadows=.2, highlights=-.2, clarity_amt=.45,
                                                vibrance_amt=.55, saturation=1.22, sharpen_amt=.5)),
    "lr_bw": ("⚫ أبيض وأسود قوي", dict(bw=(.45, .45, .1), contrast=S_STRONG, shadows=.1, highlights=-.1, clarity_amt=.55,
                                          vig=.25, grain_amt=.02, sharpen_amt=.5)),
    "lr_cinema": ("🎬 سينمائي", dict(exposure=-.1, contrast=S_MED, temp=0, shadows=.1, highlights=-.2, clarity_amt=.2,
                                      saturation=.9, vibrance_amt=.1,
                                      split=dict(shadow=(-.4, .02, .4), high=(.3, .18, -.15), strength=.45, balance=.05),
                                      fade=.03, vig=.35, grain_amt=.01)),
    "lr_golden": ("🌅 غروب ذهبي", dict(exposure=.1, temp=.6, tint=.1, contrast=S_MED, shadows=.2, highlights=-.2, clarity_amt=.2,
                                        saturation=1.05, vibrance_amt=.3,
                                        split=dict(shadow=(.1, -.02, -.12), high=(.3, .12, -.22), strength=.55),
                                        bloom=.15, vig=.2)),
    "lr_fuji": ("🍃 فوجي (أخضر بارد)", dict(contrast=S_MED, temp=-.1, tint=-.25, shadows=.2, clarity_amt=.15, saturation=.95,
                                             vibrance_amt=.25, fade=.02,
                                             split=dict(shadow=(-.1, .12, .08), high=(.05, .12, -.02), strength=.7),
                                             grain_amt=.015)),
    "lr_autumn": ("🍂 خريفي", dict(temp=.4, tint=.1, contrast=S_MED, shadows=.15, highlights=-.15, clarity_amt=.25,
                                    saturation=1.12, vibrance_amt=.25,
                                    split=dict(shadow=(.15, .02, -.1), high=(.25, .1, -.15), strength=.5), vig=.25)),
    "lr_pastel": ("🍑 باستيل ناعم", dict(exposure=.3, contrast=AIRY, shadows=.4, highlights=-.25, saturation=.85,
                                          vibrance_amt=.15, fade=.04,
                                          split=dict(shadow=(.1, .02, .08), high=(.08, .04, .02), strength=.8), clarity_amt=-.15)),
    "lr_hdr": ("🔥 HDR قوي", dict(contrast=S_MED, shadows=.4, highlights=-.4, clarity_amt=.7, vibrance_amt=.35,
                                   saturation=1.1, sharpen_amt=.7)),
}

IPHONE = {
    "ip_vivid": ("📱 Vivid (آيفون)", dict(contrast=S_MED, shadows=.15, highlights=-.1, vibrance_amt=.45, saturation=1.15,
                                           clarity_amt=.2, sharpen_amt=.4)),
    "ip_vivid_warm": ("📱 Vivid دافئ", dict(temp=.3, contrast=S_MED, shadows=.15, highlights=-.1, vibrance_amt=.45,
                                             saturation=1.15, clarity_amt=.2, sharpen_amt=.4)),
    "ip_vivid_cool": ("📱 Vivid بارد", dict(temp=-.3, contrast=S_MED, shadows=.15, highlights=-.1, vibrance_amt=.45,
                                             saturation=1.15, clarity_amt=.2, sharpen_amt=.4)),
    "ip_dramatic": ("📱 Dramatic", dict(exposure=-.1, contrast=S_STRONG, shadows=-.15, highlights=-.2, clarity_amt=.55,
                                         saturation=.88, vibrance_amt=.15, vig=.2, sharpen_amt=.5)),
    "ip_dramatic_warm": ("📱 Dramatic دافئ", dict(exposure=-.1, temp=.3, contrast=S_STRONG, shadows=-.15, highlights=-.2,
                                                   clarity_amt=.55, saturation=.9, vibrance_amt=.15, vig=.2, sharpen_amt=.5)),
    "ip_dramatic_cool": ("📱 Dramatic بارد", dict(exposure=-.1, temp=-.3, contrast=S_STRONG, shadows=-.15, highlights=-.2,
                                                   clarity_amt=.55, saturation=.9, vibrance_amt=.15, vig=.2, sharpen_amt=.5)),
    "ip_mono": ("📱 Mono", dict(bw=(.3, .59, .11), contrast=S_MED, clarity_amt=.25)),
    "ip_silvertone": ("📱 Silvertone", dict(bw=(.35, .5, .15), contrast=AIRY, clarity_amt=.2, fade=.03)),
    "ip_noir": ("📱 Noir", dict(bw=(.4, .5, .1), contrast=S_STRONG, exposure=-.15, clarity_amt=.5, vig=.3)),
}

ALL = {**LIGHTROOM, **IPHONE}


def _prep(im, fn):
    """Run fn(float_array)->float_array on an RGB image, limiting the working size."""
    rgb = im.convert("RGB")
    orig = rgb.size
    if max(orig) > MAX_SIDE:
        s = MAX_SIDE / max(orig)
        rgb = rgb.resize((max(1, int(orig[0] * s)), max(1, int(orig[1] * s))), Image.LANCZOS)
    out = _img(fn(_arr(rgb)))
    if out.size != orig:
        out = out.resize(orig, Image.LANCZOS)
    return out


def apply_preset(rgb, name, intensity=1.0):
    if name not in ALL:
        raise KeyError(name)
    kw = ALL[name][1]

    def fn(a):
        g = grade(a.copy(), **kw)
        return a + (g - a) * intensity if intensity != 1 else g
    return _prep(rgb, fn)


def enhance(rgb, level=1.0):
    """Visible 'pro' enhancement: denoise, auto levels, tone curve, shadows/highlights, clarity, vibrance, sharpen."""
    def fn(a):
        a = denoise(a, .8 * level)
        a = auto_levels(a, strength=min(1.0, .7 + .3 * level))
        a = grade(a, contrast=[(0, 0), (.25, .25 - .05 * level), (.5, .5), (.75, .75 + .06 * level), (1, 1)],
                  shadows=.45 * level, highlights=-.35 * level, clarity_amt=.5 * level, vibrance_amt=.4 * level,
                  saturation=1 + .08 * level, sharpen_amt=.9 * level)
        return a
    return _prep(rgb, fn)

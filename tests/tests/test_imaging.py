import io, os, pathlib, pytest
from PIL import Image
import imaging as I

PHOTO = os.environ.get("TEST_PHOTO", "/downloads/image-e1f5dfc6.jpg")
pytestmark = pytest.mark.skipif(not os.path.exists(PHOTO), reason="set TEST_PHOTO")

@pytest.fixture(scope="module")
def im():
    return I.load_image(open(PHOTO, "rb").read())

def test_load_bad_bytes():
    with pytest.raises(I.ImageError):
        I.load_image(b"not an image")

def test_resize_presets(im):
    assert I.resize(im, "half").size == (im.width // 2, im.height // 2)
    assert I.resize(im, "w1080").width == 1080
    assert I.resize(im, "sq1080").size == (1080, 1080)
    with pytest.raises(I.ImageError):
        I.resize(im, "nope")

@pytest.mark.parametrize("name", list(I.FILTERS))
def test_filters(im, name):
    out = I.apply_filter(im, name)
    assert out.size == im.size

@pytest.mark.parametrize("name", list(I.LOOKS))
def test_looks(im, name):
    out = I.apply_look(im, name)
    assert out.size == im.size and out.tobytes() != im.convert("RGB").tobytes()

def test_extras(im):
    for k in I.ADJUST: assert I.adjust(im, k).size == im.size
    for k in I.ROTATE: I.rotate_flip(im, k)
    assert I.rotate_flip(im, "r90").size == (im.height, im.width)
    assert I.crop_ratio(im, "1:1").size[0] == I.crop_ratio(im, "1:1").size[1]
    for k in I.BLUR: assert I.blur_sharp(im, k).size == im.size
    assert I.add_frame(im, "white").width > im.width
    assert I.add_frame(im, "round").mode == "RGBA"
    assert I.id_photo(im, "passport").size == (413, 531)
    c = I.id_photo(im, "circle"); assert c.size == (800, 800) and c.getpixel((0, 0))[3] == 0
    for k in I.CONVERT:
        b, ext = I.convert(im, k); assert len(b) > 1000
    assert len(I.convert(im, "small")[0]) < len(I.convert(im, "jpg")[0])
    assert I.add_watermark(im, "@brand").size == im.size
    with pytest.raises(I.ImageError): I.add_watermark(im, "x" * 50)
    with pytest.raises(I.ImageError): I.apply_look(im, "nope")

def test_caption_arabic(im):
    out = I.add_caption(im, "دور شطرنج مع الصحاب")
    assert out.size == im.size and out.tobytes() != im.convert("RGB").tobytes()
    with pytest.raises(I.ImageError):
        I.add_caption(im, "   ")
    with pytest.raises(I.ImageError):
        I.add_caption(im, "x" * 200)

def test_upscale2(im):
    assert I.upscale(im, 2).size == (im.width * 2, im.height * 2)

def test_upscale_bad_factor(im):
    with pytest.raises(I.ImageError):
        I.upscale(im, 8)

def test_remove_bg_has_transparency(im):
    out = I.remove_background(im)
    assert out.mode == "RGBA" and out.getchannel("A").getextrema()[0] < 50

def test_to_bytes_under_limit(im):
    b, ext = I.to_bytes(im)
    assert len(b) < 9.5e6 and ext == "jpg"

def test_caption_fallback_without_raqm(im, monkeypatch):
    from PIL import features
    monkeypatch.setattr(features, "check", lambda n: False)
    shaped = I._shape("شطرنج")
    assert shaped != "شطرنج"            # reshaped + reordered by arabic-reshaper/bidi
    assert I.add_caption(im, "شطرنج").size == im.size


def test_tiny_image_refused():
    import io as _io
    b = _io.BytesIO(); Image.new("RGB", (3, 3)).save(b, "PNG")
    with pytest.raises(I.ImageError):
        I.load_image(b.getvalue())

def test_crop_never_empty():
    thin = Image.new("RGB", (1000, 8), "red")
    for k in I.CROPS:
        try:
            out = I.crop_ratio(thin, k); assert out.width >= 1 and out.height >= 1
        except I.ImageError:
            pass

def test_big_transparent_png_is_fast_and_small():
    import time, numpy as np
    big = Image.fromarray(np.random.default_rng(0).integers(0, 255, (3000, 4000, 4), dtype=np.uint8), "RGBA")
    t = time.time(); b, ext = I.to_bytes(big)
    assert ext == "png" and len(b) <= 9.5e6 and time.time() - t < 30

def test_video_resize_never_enlarges(tmp_path):
    import videoutil, subprocess
    if not videoutil.ffmpeg_available(): pytest.skip("no ffmpeg")
    src = str(tmp_path / "s.mp4")
    subprocess.run([videoutil.FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=2:size=64x64:rate=10", "-pix_fmt", "yuv420p", src], check=True)
    assert videoutil.probe(videoutil.resize(src, "720"))["w"] == 64

"""Simulated Telegram: fake Update/Message objects, no network, no token."""
import asyncio, os, pytest
from types import SimpleNamespace as NS
import bot

PHOTO = os.environ.get("TEST_PHOTO", "/downloads/image-e1f5dfc6.jpg")


class FakeMsg:
    def __init__(self, text=None, photo=None, document=None):
        self.text, self.photo, self.document = text, photo, document
        self.sent = []   # (kind, text/caption)
    async def reply_text(self, t, **kw): self.sent.append(("text", t, kw))
    async def reply_photo(self, b, caption=None, **kw): self.sent.append(("photo", caption, b.getvalue()))
    async def reply_document(self, b, caption=None, **kw): self.sent.append(("doc", caption, b.getvalue()))
    async def reply_video(self, f, caption=None, **kw): self.sent.append(("video", caption, f.read()))


class FakeFile:
    def __init__(self, data): self.data = data; self.file_size = len(data)
    async def get_file(self): return self
    async def download_as_bytearray(self): return bytearray(self.data)


class Ctx: 
    def __init__(self): self.user_data = {}

def photo_msg():
    return FakeMsg(photo=[FakeFile(open(PHOTO, "rb").read())])

def button(msg, data):
    async def answer(): pass
    return NS(callback_query=NS(data=data, message=msg, answer=answer))

def run(c): return asyncio.run(c)

def test_full_flow():
    ctx, m = Ctx(), photo_msg()
    run(bot.on_photo(NS(message=m), ctx))
    assert m.sent[-1][1] == bot.T["menu"] and ctx.user_data["current"]
    for cb in ("a:rembg", "x:resize:half", "x:filter:sepia", "x:look:cine", "x:adj:b+", "x:rot:r90", "x:crop:1:1", "x:blur:bgblur", "x:frame:round", "x:id:passport", "x:id:circle", "c:webp", "a:up2"):
        m2 = FakeMsg()
        run(bot.on_button(button(m2, cb), ctx))
        kinds = [s[0] for s in m2.sent]
        assert ("photo" in kinds or "doc" in kinds), (cb, m2.sent)
        assert not any("⚠️" in str(s[1]) for s in m2.sent), (cb, m2.sent)
        assert not ctx.user_data["busy"]
    # reset goes back
    m3 = FakeMsg(); run(bot.on_button(button(m3, "a:reset"), ctx))
    assert ctx.user_data["current"] == ctx.user_data["original"]

def test_caption_flow():
    ctx, m = Ctx(), photo_msg()
    run(bot.on_photo(NS(message=m), ctx))
    m2 = FakeMsg(); run(bot.on_button(button(m2, "a:caption"), ctx))
    assert ctx.user_data["awaiting"] == "caption"
    t = FakeMsg(text="مساء الخير يا شباب")
    run(bot.on_text(NS(message=t), ctx))
    assert any(s[0] in ("photo", "doc") for s in t.sent)

def test_no_photo_first():
    ctx, m = Ctx(), FakeMsg()
    run(bot.on_button(button(m, "a:rembg"), ctx))
    assert m.sent[-1][1] == bot.T["need_media"]
    t = FakeMsg(text="hello"); run(bot.on_text(NS(message=t), ctx))
    assert t.sent[-1][1] == bot.T["need_media"]

@pytest.mark.parametrize("txt", ["اعمل face swap", "عايز ديب فيك", "بدل الوش", "deepfake this"])
def test_refuse_face_swap(txt):
    ctx = Ctx(); t = FakeMsg(text=txt)
    run(bot.on_text(NS(message=t), ctx))
    assert t.sent[-1][1] == bot.T["refuse_face"]

def test_refuse_other_text_and_media():
    ctx = Ctx(); ctx.user_data["current"] = b"x"
    t = FakeMsg(text="اعملي فيديو 4K"); run(bot.on_text(NS(message=t), ctx))
    assert t.sent[-1][1] == bot.T["refuse"]
    v = FakeMsg(); run(bot.on_other(NS(message=v), ctx))
    assert v.sent[-1][1] == bot.T["unsupported"]
    m = FakeMsg(); run(bot.on_button(button(m, "a:evil"), ctx))
    assert m.sent[-1][1] == bot.T["refuse"]

def test_bad_image_rejected():
    ctx, m = Ctx(), FakeMsg(photo=[FakeFile(b"garbage")])
    run(bot.on_photo(NS(message=m), ctx))
    assert "current" not in ctx.user_data and "مش قادر" in m.sent[-1][1]

def test_one_job_at_a_time():
    ctx = Ctx(); ctx.user_data["busy"] = True
    m = FakeMsg()
    run(bot.run_job(m, ctx, lambda im: im))
    assert m.sent[-1][1] == bot.T["busy"]

def test_error_message_is_clear():
    ctx, p = Ctx(), photo_msg()
    run(bot.on_photo(NS(message=p), ctx))
    m = FakeMsg()
    def boom(im): raise RuntimeError("secret internals")
    run(bot.run_job(m, ctx, boom))
    assert bot.T["fail"] in m.sent[-1][1] and "secret" not in m.sent[-1][1]
    assert not ctx.user_data["busy"]

def test_app_builds_without_network():
    app = bot.build_app("123456:TEST_PLACEHOLDER")
    assert len(app.handlers[0]) >= 5

def test_missing_token_exits(monkeypatch):
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    with pytest.raises(SystemExit):
        bot.main()

def test_light_mode_hides_and_refuses(monkeypatch):
    monkeypatch.setattr(bot, "LIGHT", True)
    texts = [b.text for row in bot.main_menu().inline_keyboard for b in row]
    assert not any("الخلفية" in t or "4x" in t for t in texts)
    ctx, p = Ctx(), photo_msg()
    run(bot.on_photo(NS(message=p), ctx))
    for cb in ("a:rembg", "a:up4"):
        m = FakeMsg(); run(bot.on_button(button(m, cb), ctx))
        assert m.sent[-1][1] == bot.T["refuse"]


def test_watermark_flow():
    ctx, m = Ctx(), photo_msg()
    run(bot.on_photo(NS(message=m), ctx))
    run(bot.on_button(button(FakeMsg(), "a:watermark"), ctx))
    assert ctx.user_data["awaiting"] == "watermark"
    t = FakeMsg(text="@mybrand"); run(bot.on_text(NS(message=t), ctx))
    assert any(s[0] in ("photo", "doc") for s in t.sent)

def test_all_menus_open_and_all_buttons_work():
    ctx, m = Ctx(), photo_msg()
    run(bot.on_photo(NS(message=m), ctx))
    for name in bot.photo_menus():
        mm = FakeMsg(); run(bot.on_button(button(mm, "m:" + name), ctx))
        assert mm.sent[-1][0] == "text" and mm.sent[-1][2].get("reply_markup"), name
    # every button in every menu runs without an error message (filters/looks/etc. on the real photo)
    for name, (title, kb) in bot.photo_menus().items():
        for row in kb().inline_keyboard:
            for b in row:
                if b.callback_data.startswith(("x:", "c:")):
                    mm = FakeMsg(); run(bot.on_button(button(mm, b.callback_data), ctx))
                    assert not any("⚠️" in str(s[1]) for s in mm.sent), b.callback_data


# ---------- video ----------
import subprocess, shutil
VID = "/tmp/test_video.mp4"

@pytest.fixture(scope="module")
def video_file():
    import videoutil
    if not videoutil.ffmpeg_available():
        pytest.skip("no ffmpeg")
    subprocess.run([videoutil.FFMPEG, "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc=duration=12:size=640x360:rate=25",
                    "-f", "lavfi", "-i", "sine=duration=12", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", VID], check=True)
    return VID

class FakeVideo:
    def __init__(self, path, duration=12):
        self.path, self.duration = path, duration
        self.file_size = os.path.getsize(path)
    async def get_file(self): return self
    async def download_to_drive(self, dest): shutil.copy(self.path, dest)

def test_video_flow(video_file):
    ctx = Ctx(); m = FakeMsg(); m.video = FakeVideo(video_file)
    run(bot.on_video(NS(message=m), ctx))
    assert m.sent[-1][1] == bot.T["vmenu"]
    for cb in ("v:trim:f5", "v:size:480", "v:small", "v:mute"):
        mm = FakeMsg(); run(bot.on_button(button(mm, cb), ctx))
        assert any(s[0] == "video" and len(s[2]) > 1000 for s in mm.sent), (cb, mm.sent)
    run(bot.on_button(button(FakeMsg(), "a:vcaption"), ctx))
    t = FakeMsg(text="مرحبا"); run(bot.on_text(NS(message=t), ctx))
    assert any(s[0] == "video" for s in t.sent)
    t = FakeMsg(text="0-1"); run(bot.on_text(NS(message=t), ctx))       # typed trim
    assert any(s[0] == "video" for s in t.sent)
    r = FakeMsg(); run(bot.on_button(button(r, "a:vreset"), ctx))
    assert ctx.user_data["video"] == ctx.user_data["video_orig"]

def test_video_too_long_and_4k(video_file):
    ctx = Ctx(); m = FakeMsg(); m.video = FakeVideo(video_file, duration=45)
    run(bot.on_video(NS(message=m), ctx))
    assert "أطول" in m.sent[-1][1] and "video" not in ctx.user_data
    m = FakeMsg(); m.video = FakeVideo(video_file); run(bot.on_video(NS(message=m), ctx))
    t = FakeMsg(text="حوله 4K"); run(bot.on_text(NS(message=t), ctx))
    assert t.sent[-1][1] == bot.T["no4k"]


def test_temp_files_cleaned(video_file):
    ctx = Ctx(); m = FakeMsg(); m.video = FakeVideo(video_file)
    run(bot.on_video(NS(message=m), ctx))
    d = os.path.dirname(ctx.user_data["video"])
    run(bot.on_button(button(FakeMsg(), "v:mute"), ctx))
    assert len(os.listdir(d)) >= 2
    p = photo_msg(); run(bot.on_photo(NS(message=p), ctx))     # a new photo drops the old video and its folder
    assert not os.path.exists(d)

def test_oversize_files_refused():
    ctx = Ctx(); big = FakeFile(b"x"); big.file_size = 30 * 1024 * 1024
    m = FakeMsg(photo=[big]); run(bot.on_photo(NS(message=m), ctx))
    assert m.sent[-1][1] == bot.T["too_big"]
    m2 = FakeMsg(); m2.video = big; run(bot.on_video(NS(message=m2), ctx))
    assert m2.sent[-1][1] == bot.T["too_big"]

def test_broken_video_refused_and_folder_removed(tmp_path):
    f = tmp_path / "fake.mp4"; f.write_bytes(b"not a video")
    ctx = Ctx(); m = FakeMsg(); m.video = FakeVideo(str(f))
    run(bot.on_video(NS(message=m), ctx))
    assert "مش قادر" in m.sent[-1][1] and "video" not in ctx.user_data

def test_rotated_phone_video_caption_matches_display(video_file, tmp_path):
    import videoutil
    rot = str(tmp_path / "rot.mp4")
    subprocess.run([videoutil.FFMPEG, "-y", "-loglevel", "error", "-display_rotation", "90", "-i", video_file, "-c", "copy", rot], check=True)
    assert videoutil.probe(rot)["h"] > videoutil.probe(rot)["w"]          # reported as displayed (portrait)
    out = videoutil.caption(rot, "اختبار")
    assert videoutil.probe(out)["h"] > videoutil.probe(out)["w"]

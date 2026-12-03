"""Telegram photo + short-video editing bot. Token comes from env var BOT_TOKEN."""
import asyncio
import io
import logging
import os
import re
import shutil
import tempfile

from telegram import InlineKeyboardButton as B, InlineKeyboardMarkup as M, Update
from telegram.ext import (Application, CallbackQueryHandler, CommandHandler,
                          ContextTypes, MessageHandler, filters)

import grading as G
import imaging as I
import videoutil as V

log = logging.getLogger("photobot")
MAX_DOWNLOAD = 15 * 1024 * 1024
LIGHT = os.environ.get("LIGHT") == "1"   # light mode for small free hosts: no background removal, no 4x
VIDEO_ON = os.environ.get("VIDEO", "1") == "1"
CPU_SLOT = asyncio.Semaphore(1)          # only one heavy job at a time on the whole bot

T = {
    "start": "أهلاً! 👋\nابعتلي صورة أو فيديو قصير (لحد 30 ثانية) وأنا أعدله: فلاتر وستايلات، ضبط الألوان، قص وتدوير، إطارات، كتابة، تحسين الجودة وغيرها.\nمفيش تبديل وشوش ولا تزييف.",
    "menu": "اختار إيه اللي تعمله في الصورة 👇",
    "vmenu": "اختار إيه اللي تعمله في الفيديو 👇",
    "need_media": "ابعتلي صورة أو فيديو قصير الأول 📷",
    "busy": "استنى شوية، لسه شغال على الطلب اللي قبله ⏳",
    "refuse": "ده مش من اللي أقدر أعمله. أنا بعدّل الصور والفيديوهات القصيرة بس. ابعت صورة أو فيديو وهتلاقي الأزرار.",
    "refuse_face": "لا، مبعملش تبديل وشوش ولا تزييف (ديب فيك) ولا تعديل يخدع الناس. ابعت صورة وجرب باقي الأزرار.",
    "no4k": "معنديش تحويل فيديو لـ 4K حقيقي. اللي أقدر أعمله للفيديو: قص، تغيير المقاس، كتابة، ضغط، كتم الصوت.",
    "unsupported": "بشتغل على الصور والفيديوهات القصيرة بس (مفيش ملصقات ولا ملفات تانية).",
    "too_big": "الملف كبير أوي (أكتر من 15 ميجا للصور / 20 ميجا للفيديو). ابعت نسخة أصغر.",
    "ask_caption": "اكتب النص اللي عايزه على الصورة (حتى 120 حرف) ✍️\nأو اضغط إلغاء.",
    "ask_watermark": "اكتب النص اللي عايزه كعلامة مائية (حتى 40 حرف) 💧\nأو اضغط إلغاء.",
    "ask_trim": "اكتب القص كده: 3-10 (يعني من ثانية 3 لثانية 10) ✂️\nأو اضغط إلغاء.",
    "up4_wait": "تحسين 4x بطيء. استنى من دقيقة لدقيقتين ⏳",
    "rembg_tip": "💡 شيل الخلفية بيدّي أحسن نتيجة لما يبقى في حاجة/شخص واحد واضح في الصورة.",
    "working": "ثواني وهخلصها... ⏳",
    "vworking": "بعالج الفيديو، ممكن ياخد لحد دقيقة ⏳",
    "fail": "حصلت مشكلة وأنا بعدّل الملف. جرب تاني أو ابعت ملف تاني.",
    "reset": "رجعت للأصل ✅",
    "cancelled": "تمام، ألغيت.",
    "novideo": "تعديل الفيديو مش شغال هنا دلوقتي. ابعت صورة.",
}
FACE_WORDS = re.compile(r"(face\s*swap|deep\s*fake|deepfake|ديب\s*فيك|تبديل\s*(ال)?وش|بدل\s*(ال)?وش|تزييف|عري|ازالة\s*الملابس|إزالة\s*الملابس)", re.I)
FOURK = re.compile(r"(4\s*k|فور\s*كي|٤\s*k)", re.I)


def _grid(items, prefix, cols=2):
    btns = [B(label, callback_data=f"{prefix}:{k}") for k, label in items]
    rows = [btns[i:i + cols] for i in range(0, len(btns), cols)]
    rows.append([B("⬅️ رجوع", callback_data="m:main")])
    return M(rows)


def _labels(d, idx=0):
    return [(k, v if isinstance(v, str) else v[idx]) for k, v in d.items()]


# menu name -> (title, keyboard builder)
def photo_menus():
    return {
        "looks": ("اختار الستايل 🎨", lambda: _grid(_labels(I.LOOKS), "x:look")),
        "lr": ("بريسيتات لايت روم 🎞️ (قوية)", lambda: _grid(_labels(G.LIGHTROOM), "x:look")),
        "iphone": ("فلاتر آيفون 📱", lambda: _grid(_labels(G.IPHONE), "x:look")),
        "filters": ("اختار الفلتر:", lambda: _grid(_labels(I.FILTERS), "x:filter")),
        "adjust": ("ضبط الصورة:", lambda: _grid(list(I.ADJUST.items()), "x:adj")),
        "rotate": ("تدوير وقلب:", lambda: _grid(list(I.ROTATE.items()), "x:rot")),
        "crop": ("قص بمقاس جاهز:", lambda: _grid(list(I.CROPS.items()), "x:crop", 1)),
        "resize": ("اختار المقاس:", lambda: _grid(_labels(I.RESIZE_PRESETS), "x:resize", 1)),
        "blur": ("تغبيش وحدة:", lambda: _grid(list(I.BLUR.items()), "x:blur")),
        "frame": ("اختار الإطار:", lambda: _grid(list(I.FRAMES.items()), "x:frame")),
        "id": ("جواز وبروفايل:", lambda: _grid(list(I.IDS.items()), "x:id", 1)),
        "convert": ("تحويل أو ضغط (هيتبعت كملف):", lambda: _grid(list(I.CONVERT.items()), "c", 2)),
    }


def main_menu():
    rows = [
        [B("✨ تحسين احترافي", callback_data="x:adj:pro"), B("💥 تحسين قوي", callback_data="x:adj:max")],
        [B("🎞️ بريسيتات لايت روم", callback_data="m:lr"), B("📱 فلاتر آيفون", callback_data="m:iphone")],
        [B("🎨 ستايلات", callback_data="m:looks"), B("🖌️ فلاتر", callback_data="m:filters")],
        [B("☀️ ضبط الألوان", callback_data="m:adjust"), B("🔄 تدوير وقلب", callback_data="m:rotate")],
        [B("✂️ قص", callback_data="m:crop"), B("📐 المقاس", callback_data="m:resize")],
        [B("🖼️ إطار", callback_data="m:frame"), B("🌫️ تغبيش/حدة", callback_data="m:blur")],
        [B("📝 اكتب على الصورة", callback_data="a:caption"), B("💧 علامة مائية", callback_data="a:watermark")],
        [B("🪪 جواز/بروفايل", callback_data="m:id"), B("📤 تحويل/ضغط", callback_data="m:convert")],
        [B("🔍 تكبير 2x (دقة أعلى)", callback_data="a:up2")],
    ]
    if not LIGHT:
        rows.insert(0, [B("✂️ شيل الخلفية", callback_data="a:rembg"), B("🔍 تحسين 4x (بطيء)", callback_data="a:up4")])
    rows.append([B("↩️ الصورة الأصلية", callback_data="a:reset")])
    return M(rows)


def video_menu():
    return M([
        [B("✂️ قص", callback_data="m:vtrim"), B("📐 المقاس", callback_data="m:vsize")],
        [B("📝 اكتب على الفيديو", callback_data="a:vcaption"), B("🗜️ ضغط", callback_data="v:small")],
        [B("🔇 كتم الصوت", callback_data="v:mute"), B("↩️ الفيديو الأصلي", callback_data="a:vreset")],
    ])


def video_menus():
    return {
        "vtrim": ("اختار القص (أو اكتب مثلاً 3-10):", lambda: M(
            [[B(l, callback_data=f"v:trim:{k}")] for k, l in V.TRIMS.items()]
            + [[B("✍️ اكتب الثواني بنفسي", callback_data="a:vtrimcustom")], [B("⬅️ رجوع", callback_data="m:vmain")]])),
        "vsize": ("اختار المقاس:", lambda: M(
            [[B(l, callback_data=f"v:size:{k}")] for k, l in V.SIZES.items()] + [[B("⬅️ رجوع", callback_data="m:vmain")]])),
    }


IMG_OPS = {
    "look": I.apply_look, "filter": I.apply_filter, "adj": I.adjust, "rot": I.rotate_flip,
    "crop": I.crop_ratio, "resize": I.resize, "blur": I.blur_sharp, "frame": I.add_frame, "id": I.id_photo,
}


async def start(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(T["start"])


def _drop_video_files(ud):
    """Delete the previous video and every intermediate file (the whole temp folder)."""
    dirs = set()
    for k in ("video_orig", "video"):
        p = ud.pop(k, None)
        if p:
            dirs.add(os.path.dirname(p))
    for f in ud.pop("video_tmp", []):
        dirs.add(os.path.dirname(f))
    for d in dirs:
        if os.path.basename(d).startswith("pbot_"):
            shutil.rmtree(d, ignore_errors=True)


async def on_photo(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    f = msg.photo[-1] if msg.photo else msg.document
    if f.file_size and f.file_size > MAX_DOWNLOAD:
        await msg.reply_text(T["too_big"]); return
    tg_file = await f.get_file()
    data = bytes(await tg_file.download_as_bytearray())
    try:
        I.load_image(data)
    except I.ImageError as e:
        await msg.reply_text(str(e)); return
    _drop_video_files(ctx.user_data)
    ctx.user_data.update(original=data, current=data, awaiting=None, mode="photo")
    await msg.reply_text(T["menu"], reply_markup=main_menu())


async def on_video(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    msg = update.message
    if not VIDEO_ON or not V.ffmpeg_available():
        await msg.reply_text(T["novideo"]); return
    f = msg.video or msg.document or msg.video_note
    if f.file_size and f.file_size > V.MAX_BYTES:
        await msg.reply_text(T["too_big"]); return
    if getattr(f, "duration", None) and f.duration > V.MAX_SECONDS:
        await msg.reply_text(f"الفيديو أطول من {V.MAX_SECONDS} ثانية. ابعت فيديو أقصر."); return
    tg_file = await f.get_file()
    d = tempfile.mkdtemp(prefix="pbot_")
    path = os.path.join(d, "in.mp4")
    await tg_file.download_to_drive(path)
    try:
        await asyncio.to_thread(V.check, path)
    except I.ImageError as e:
        shutil.rmtree(d, ignore_errors=True)
        await msg.reply_text(str(e)); return
    _drop_video_files(ctx.user_data)
    ctx.user_data.update(video_orig=path, video=path, awaiting=None, mode="video", video_tmp=[])
    await msg.reply_text(T["vmenu"], reply_markup=video_menu())


async def on_text(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    text = update.message.text or ""
    ud = ctx.user_data
    if FACE_WORDS.search(text):
        await update.message.reply_text(T["refuse_face"]); return
    aw = ud.get("awaiting")
    if aw:
        ud["awaiting"] = None
        if aw == "caption" and ud.get("current"):
            await run_job(update.message, ctx, lambda im: I.add_caption(im, text)); return
        if aw == "watermark" and ud.get("current"):
            await run_job(update.message, ctx, lambda im: I.add_watermark(im, text)); return
        if aw == "vcaption" and ud.get("video"):
            await run_video_job(update.message, ctx, lambda p: V.caption(p, text)); return
        if aw == "vtrim" and ud.get("video"):
            await run_video_job(update.message, ctx, lambda p: V.trim(p, text)); return
    if ud.get("mode") == "video" and FOURK.search(text):
        await update.message.reply_text(T["no4k"]); return
    if ud.get("mode") == "video" and re.fullmatch(r"\s*\d+(\.\d+)?\s*[-–]\s*\d+(\.\d+)?\s*", text) and ud.get("video"):
        await run_video_job(update.message, ctx, lambda p: V.trim(p, text)); return
    if ud.get("current") or ud.get("video"):
        await update.message.reply_text(T["refuse"])
    else:
        await update.message.reply_text(T["need_media"])


async def on_other(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(T["unsupported"])


async def on_button(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    ud = ctx.user_data
    msg = q.message
    kind, _, rest = data.partition(":")
    has_photo, has_video = bool(ud.get("current")), bool(ud.get("video"))
    if not (has_photo or has_video):
        await msg.reply_text(T["need_media"]); return
    if kind == "m":
        if rest == "main":
            if ud.get("mode") == "video": await msg.reply_text(T["vmenu"], reply_markup=video_menu())
            else: await msg.reply_text(T["menu"], reply_markup=main_menu())
        elif rest == "vmain":
            await msg.reply_text(T["vmenu"], reply_markup=video_menu())
        elif rest in video_menus() and has_video:
            title, kb = video_menus()[rest]; await msg.reply_text(title, reply_markup=kb())
        elif rest in photo_menus() and has_photo:
            title, kb = photo_menus()[rest]; await msg.reply_text(title, reply_markup=kb())
        else:
            await msg.reply_text(T["refuse"])
    elif kind == "x" and has_photo:
        op, _, arg = rest.partition(":")
        if op in IMG_OPS:
            await run_job(msg, ctx, lambda im: IMG_OPS[op](im, arg), as_file=(op == "id" and arg == "circle"))
        else:
            await msg.reply_text(T["refuse"])
    elif kind == "c" and has_photo:
        await run_convert(msg, ctx, rest)
    elif kind == "v" and has_video:
        op, _, arg = rest.partition(":")
        fn = {"trim": lambda p: V.trim(p, arg), "size": lambda p: V.resize(p, arg),
              "small": V.compress, "mute": V.mute}.get(op)
        if fn: await run_video_job(msg, ctx, fn)
        else: await msg.reply_text(T["refuse"])
    elif kind == "a":
        await on_action(msg, ctx, rest)
    else:
        await msg.reply_text(T["refuse"])


async def on_action(msg, ctx, arg):
    ud = ctx.user_data
    cancel = M([[B("إلغاء", callback_data="a:cancel")]])
    if arg == "cancel":
        ud["awaiting"] = None
        await msg.reply_text(T["cancelled"], reply_markup=video_menu() if ud.get("mode") == "video" else main_menu())
    elif arg == "reset" and ud.get("current"):
        ud["current"] = ud["original"]
        await msg.reply_text(T["reset"], reply_markup=main_menu())
    elif arg == "vreset" and ud.get("video"):
        ud["video"] = ud["video_orig"]
        await msg.reply_text(T["reset"], reply_markup=video_menu())
    elif arg == "caption" and ud.get("current"):
        ud["awaiting"] = "caption"; await msg.reply_text(T["ask_caption"], reply_markup=cancel)
    elif arg == "watermark" and ud.get("current"):
        ud["awaiting"] = "watermark"; await msg.reply_text(T["ask_watermark"], reply_markup=cancel)
    elif arg == "vcaption" and ud.get("video"):
        ud["awaiting"] = "vcaption"; await msg.reply_text(T["ask_caption"], reply_markup=cancel)
    elif arg == "vtrimcustom" and ud.get("video"):
        ud["awaiting"] = "vtrim"; await msg.reply_text(T["ask_trim"], reply_markup=cancel)
    elif arg in ("rembg", "up4") and LIGHT:
        await msg.reply_text(T["refuse"])
    elif arg == "rembg" and ud.get("current"):
        await msg.reply_text(T["rembg_tip"])
        await run_job(msg, ctx, I.remove_background, as_file=True)
    elif arg in ("up2", "up4") and ud.get("current"):
        n = int(arg[-1])
        if n == 4:
            await msg.reply_text(T["up4_wait"])
        await run_job(msg, ctx, lambda im: I.upscale(im, n), as_file=True, quiet=(n == 4))
    else:
        await msg.reply_text(T["refuse"])


async def run_job(message, ctx, fn, as_file=False, quiet=False):
    """One edit. One job per user at a time; one heavy job at a time overall."""
    ud = ctx.user_data
    if ud.get("busy"):
        await message.reply_text(T["busy"]); return
    ud["busy"] = True
    try:
        if not quiet:
            await message.reply_text(T["working"])
        async with CPU_SLOT:
            def work():
                out = fn(I.load_image(ud["current"]))
                return I.to_bytes(out)
            blob, ext = await asyncio.to_thread(work)
        ud["current"] = blob
        bio = io.BytesIO(blob); bio.name = f"edited.{ext}"
        if as_file or ext == "png":
            await message.reply_document(bio, caption="تمام ✅ (ملف بجودة كاملة)")
        else:
            await message.reply_photo(bio, caption="تمام ✅")
        await message.reply_text(T["menu"], reply_markup=main_menu())
    except I.ImageError as e:
        await message.reply_text(f"⚠️ {e}")
    except Exception:
        log.exception("job failed")
        await message.reply_text("⚠️ " + T["fail"])
    finally:
        ud["busy"] = False


async def run_convert(message, ctx, fmt):
    """Send the current photo converted/compressed as a file. Does not change the current photo."""
    ud = ctx.user_data
    if ud.get("busy"):
        await message.reply_text(T["busy"]); return
    ud["busy"] = True
    try:
        blob, ext = await asyncio.to_thread(lambda: I.convert(I.load_image(ud["current"]), fmt))
        bio = io.BytesIO(blob); bio.name = f"photo.{ext}"
        kb = len(blob) // 1024
        await message.reply_document(bio, caption=f"تمام ✅ ({ext.upper()} - {kb} KB)")
        await message.reply_text(T["menu"], reply_markup=main_menu())
    except I.ImageError as e:
        await message.reply_text(f"⚠️ {e}")
    except Exception:
        log.exception("convert failed")
        await message.reply_text("⚠️ " + T["fail"])
    finally:
        ud["busy"] = False


async def run_video_job(message, ctx, fn):
    ud = ctx.user_data
    if ud.get("busy"):
        await message.reply_text(T["busy"]); return
    ud["busy"] = True
    try:
        await message.reply_text(T["vworking"])
        async with CPU_SLOT:
            out = await asyncio.to_thread(fn, ud["video"])
        ud.setdefault("video_tmp", []).append(out)
        ud["video"] = out
        with open(out, "rb") as f:
            await message.reply_video(f, caption="تمام ✅", supports_streaming=True)
        await message.reply_text(T["vmenu"], reply_markup=video_menu())
    except I.ImageError as e:
        await message.reply_text(f"⚠️ {e}")
    except Exception:
        log.exception("video job failed")
        await message.reply_text("⚠️ " + T["fail"])
    finally:
        ud["busy"] = False


def build_app(token: str) -> Application:
    app = Application.builder().token(token).build()
    app.add_handler(CommandHandler(["start", "help"], start))
    app.add_handler(MessageHandler(filters.PHOTO | filters.Document.IMAGE, on_photo))
    app.add_handler(MessageHandler(filters.VIDEO | filters.Document.VIDEO | filters.VIDEO_NOTE, on_video))
    app.add_handler(CallbackQueryHandler(on_button))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, on_text))
    app.add_handler(MessageHandler(~filters.COMMAND, on_other))
    return app


def main():
    token = os.environ.get("BOT_TOKEN")
    if not token:
        raise SystemExit("Set the BOT_TOKEN environment variable first (see README.md).")
    logging.basicConfig(level=logging.INFO)
    for noisy in ("httpx", "httpcore"):          # these log URLs that contain the token
        logging.getLogger(noisy).setLevel(logging.WARNING)
    app = build_app(token)
    base = os.environ.get("WEBHOOK_URL") or os.environ.get("RENDER_EXTERNAL_URL")
    if base:
        # Webhook mode (for Render free: the host sleeps and Telegram's request wakes it).
        secret = os.environ.get("WEBHOOK_SECRET")
        if not secret:
            raise SystemExit("Set WEBHOOK_SECRET (random letters/numbers) for webhook mode.")
        path = "hook-" + secret
        app.run_webhook(listen="0.0.0.0", port=int(os.environ.get("PORT", "10000")),
                        url_path=path, webhook_url=f"{base.rstrip('/')}/{path}",
                        secret_token=secret, drop_pending_updates=True)
    else:
        app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()

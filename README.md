# بوت تعديل الصور على تليجرام (Photo Editing Telegram Bot)

Photos only. No video, no face swap, no deepfake (the bot refuses these).
All Arabic (Egyptian-friendly) buttons. One job at a time.

Photo buttons: 14 looks (phone/camera style), 8 filters, brightness/contrast/saturation/auto, rotate/flip, crop presets,
resize, border/frame, blur/sharpen, caption, watermark text, passport 35x45 and round profile photo, convert/compress
(JPG/PNG/WebP), upscale 2x, upscale 4x (slow), remove background.
Video (max 30 s, max 20 MB): trim, resize (480p/720p/square), caption, compress, mute. There is no real 4K video upscaling;
the bot says so if asked.

## Run it on your own PC (free)
1. Install Python 3.10 or newer (python.org).
2. Open a terminal in this folder and run:
   ```
   pip install -r requirements.txt
   ```
3. Create a bot with @BotFather in Telegram (free) and copy the token. Keep it private.
4. Put the token in an environment variable and start the bot:
   - Windows (PowerShell): `$env:BOT_TOKEN="PASTE_TOKEN"; python bot.py`
   - Mac/Linux: `BOT_TOKEN=PASTE_TOKEN python bot.py`
5. Send `/start` to your bot, then send a photo.

The bot only works while this window is open and the PC is on and online.
The token is never saved in any file. Do not send it to anyone.

First use of each feature downloads its free AI model once (about 4.5 MB background removal,
0.04 MB for 2x, 38 MB for 4x) into the `models` folder. Needs internet that first time.

## Tests (no token needed)
```
pytest
```
Uses `/downloads/image-e1f5dfc6.jpg` by default; set `TEST_PHOTO=path/to/photo.jpg` to use another.
Telegram is simulated with fake messages, so nothing is sent anywhere.

## Notes and limits
- Memory: remove background about 0.6 GB RAM, 4x upscale about 1.5 GB RAM (2x is small). A normal PC is fine.
  Render free (512 MB RAM) is too small for background removal and 4x.
- Remove background works best with one clear subject (a person, a product). A whole-scene photo gives a poor cut-out.
- 4x: the photo is first shrunk so its long side is at most 720 px, so a big photo ends near 3200 px long side
  (about the same as 2x on a big photo). Small photos get a true 4x. It takes about 1 minute on a 2-core CPU.
- 2x: input long side capped at 1600 px.
- Results are sent as a file (full quality) for background removal and upscale, as a normal photo for the rest.
  Each result becomes the new current photo, so you can chain edits. "الصورة الأصلية" goes back.
- Free upscalers are good at clean edges, not magic. They do not invent new detail like paid AI tools.
- Photo size limit 15 MB in, 25 megapixels.
- Optional: `python demo.py photo.jpg outdir` makes before/after images.

## Light mode and Render free (webhook)
- `LIGHT=1` hides background removal and 4x (they need too much RAM for a 512 MB host). Use `requirements-light.txt`.
- If `WEBHOOK_URL` (Render sets `RENDER_EXTERNAL_URL` itself) is set, the bot runs as a webhook server instead of polling.
  Also set `WEBHOOK_SECRET` to random letters/numbers. Start command: `python bot.py`.
- Render free web services sleep after 15 min idle; the first message after that waits about 1 minute.
- Env vars to set on the host: BOT_TOKEN (secret), WEBHOOK_SECRET, LIGHT=1.

## Video
Needs ffmpeg. If it is not installed, `pip install imageio-ffmpeg` (in requirements) supplies one. Set `VIDEO=0` to turn video off.
Telegram bots can download files up to 20 MB, so longer/larger videos are refused with a clear message.
Video on Render free (512 MB, slow shared CPU) is untested: expect slow edits on 720p.

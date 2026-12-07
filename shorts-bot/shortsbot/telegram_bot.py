"""Telegram front-end.

Send the bot a video and it replies with vertical shorts of the best moments.

  TELEGRAM_BOT_TOKEN=123:abc python -m shortsbot.telegram_bot

Environment:
  TELEGRAM_BOT_TOKEN   required, from @BotFather
  ALLOWED_USER_IDS     optional comma-separated Telegram user ids; others are ignored
  TELEGRAM_API_URL     optional local Bot API server (lifts the 20 MB download limit),
                       e.g. http://localhost:8081/bot
  SHORTSBOT_WORKDIR    optional scratch directory (default: system temp)
"""

from __future__ import annotations

import asyncio
import logging
import os
import shutil
import tempfile
from pathlib import Path

from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import (Application, ApplicationBuilder, CommandHandler, ContextTypes,
                          MessageHandler, filters)

from .captions import transcribe, whisper_available
from .editor import MODES, ShortOptions, make_short
from .highlights import Segment, find_highlights, fmt_ts, parse_ts

log = logging.getLogger("shortsbot")

DEFAULTS = {"count": 3, "length": 30, "mode": "blur", "captions": False, "speed": 1.0}
HELP = (
    "🎬 *Shorts bot*\n\n"
    "Send me a video and I'll cut the best moments into vertical 9:16 shorts.\n\n"
    "*In the video's caption (optional):*\n"
    "`auto 3 30` – 3 shorts of ~30 s (default)\n"
    "`clip 1:20 1:55` – one short from that range\n"
    "`title Your headline here` – add a headline\n\n"
    "*Commands (apply to the last video you sent):*\n"
    "/auto `[count] [seconds]` – find & render highlights\n"
    "/clip `start end` – render a specific range\n"
    "/analyze – list best moments without rendering\n"
    "/title `text` | /title off – headline for next renders\n\n"
    "*Settings:* /mode blur|crop|fit · /captions on|off · /speed 1.1 · /settings"
)


def _allowed(update: Update) -> bool:
    ids = os.environ.get("ALLOWED_USER_IDS", "").strip()
    if not ids:
        return True
    user = update.effective_user
    return bool(user) and str(user.id) in {x.strip() for x in ids.split(",")}


def _settings(ctx: ContextTypes.DEFAULT_TYPE) -> dict:
    for k, v in DEFAULTS.items():
        ctx.chat_data.setdefault(k, v)
    return ctx.chat_data


def _workdir(chat_id: int) -> Path:
    base = Path(os.environ.get("SHORTSBOT_WORKDIR") or tempfile.gettempdir())
    d = base / "shortsbot" / str(chat_id)
    d.mkdir(parents=True, exist_ok=True)
    return d


async def _render_and_send(update: Update, ctx: ContextTypes.DEFAULT_TYPE,
                           segs: list[Segment]) -> None:
    s = _settings(ctx)
    src = Path(s["video"])
    chat = update.effective_chat
    for i, seg in enumerate(segs, 1):
        await chat.send_action(ChatAction.UPLOAD_VIDEO)
        caps = []
        if s["captions"]:
            caps = await asyncio.to_thread(transcribe, src, seg.start, seg.end)
        opts = ShortOptions(mode=s["mode"], title=s.get("title"), captions=caps, speed=s["speed"])
        out = src.parent / f"short_{i:02d}.mp4"
        await asyncio.to_thread(make_short, src, out, seg.start, seg.end, opts)
        with out.open("rb") as fh:
            await chat.send_video(fh, supports_streaming=True, width=opts.width, height=opts.height,
                                  caption=f"#{i} · {fmt_ts(seg.start)}–{fmt_ts(seg.end)}",
                                  read_timeout=300, write_timeout=300)
        out.unlink(missing_ok=True)


def _need_video(ctx: ContextTypes.DEFAULT_TYPE) -> bool:
    v = ctx.chat_data.get("video")
    return not v or not Path(v).exists()


async def _run(update: Update, coro) -> None:
    try:
        await coro
    except Exception as e:  # report failures to the user instead of going silent
        log.exception("job failed")
        await update.effective_message.reply_text(f"⚠️ {type(e).__name__}: {str(e)[-500:]}")


# ------------------------------------------------------------------------ handlers

async def cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if _allowed(update):
        await update.effective_message.reply_markdown(HELP)


async def cmd_settings(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    s = _settings(ctx)
    await update.effective_message.reply_text(
        f"count={s['count']}  length={s['length']}s  mode={s['mode']}\n"
        f"captions={'on' if s['captions'] else 'off'}  speed={s['speed']}\n"
        f"title={s.get('title') or '—'}\n"
        f"video={'loaded' if not _need_video(ctx) else 'none'}")


async def cmd_mode(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    if ctx.args and ctx.args[0] in MODES:
        _settings(ctx)["mode"] = ctx.args[0]
        await update.effective_message.reply_text(f"Mode set to {ctx.args[0]}.")
    else:
        await update.effective_message.reply_text("Usage: /mode blur|crop|fit")


async def cmd_captions(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    on = bool(ctx.args) and ctx.args[0].lower() in ("on", "1", "yes", "true")
    if on and not whisper_available():
        await update.effective_message.reply_text(
            "Captions need faster-whisper installed on the server (pip install faster-whisper).")
        return
    _settings(ctx)["captions"] = on
    await update.effective_message.reply_text(f"Captions {'on' if on else 'off'}.")


async def cmd_speed(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    try:
        v = float(ctx.args[0])
        if not 0.5 <= v <= 2.0:
            raise ValueError
    except (IndexError, ValueError):
        await update.effective_message.reply_text("Usage: /speed 1.15  (0.5–2.0)")
        return
    _settings(ctx)["speed"] = v
    await update.effective_message.reply_text(f"Speed set to {v}×.")


async def cmd_title(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    text = " ".join(ctx.args).strip()
    _settings(ctx)["title"] = None if text.lower() in ("", "off", "none") else text[:120]
    await update.effective_message.reply_text(f"Title: {_settings(ctx)['title'] or 'off'}")


async def cmd_auto(update: Update, ctx: ContextTypes.DEFAULT_TYPE, args: list[str] | None = None) -> None:
    if not _allowed(update):
        return
    if _need_video(ctx):
        await update.effective_message.reply_text("Send me a video first.")
        return
    s = _settings(ctx)
    args = ctx.args if args is None else args
    try:
        if args:
            s["count"] = max(1, min(10, int(args[0])))
        if len(args) > 1:
            s["length"] = max(5, min(180, int(float(args[1]))))
    except ValueError:
        await update.effective_message.reply_text("Usage: /auto [count] [seconds]")
        return

    async def job():
        await update.effective_message.reply_text(
            f"🔎 Finding the best {s['count']} moment(s) of ~{s['length']}s…")
        segs = await asyncio.to_thread(find_highlights, s["video"], s["count"], s["length"])
        await update.effective_message.reply_text(
            "Rendering:\n" + "\n".join(f"{i}. {seg}" for i, seg in enumerate(segs, 1)))
        await _render_and_send(update, ctx, segs)
        await update.effective_message.reply_text("✅ Done. /clip start end to fine-tune any of them.")
    await _run(update, job())


async def cmd_clip(update: Update, ctx: ContextTypes.DEFAULT_TYPE, args: list[str] | None = None) -> None:
    if not _allowed(update):
        return
    if _need_video(ctx):
        await update.effective_message.reply_text("Send me a video first.")
        return
    args = ctx.args if args is None else args
    try:
        seg = Segment(parse_ts(args[0]), parse_ts(args[1]))
        if seg.duration <= 0:
            raise ValueError
    except (IndexError, ValueError):
        await update.effective_message.reply_text("Usage: /clip 1:20 1:55")
        return
    await _run(update, _render_and_send(update, ctx, [seg]))


async def cmd_analyze(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    if _need_video(ctx):
        await update.effective_message.reply_text("Send me a video first.")
        return
    s = _settings(ctx)

    async def job():
        segs = await asyncio.to_thread(find_highlights, s["video"], 5, s["length"])
        await update.effective_message.reply_text(
            "Best moments:\n" + "\n".join(f"{i}. {seg}" for i, seg in enumerate(segs, 1))
            + "\n\nRender one with /clip start end")
    await _run(update, job())


async def on_video(update: Update, ctx: ContextTypes.DEFAULT_TYPE) -> None:
    if not _allowed(update):
        return
    msg = update.effective_message
    media = msg.video or msg.document or msg.video_note
    if media is None:
        return
    s = _settings(ctx)
    work = _workdir(update.effective_chat.id)
    for old in work.iterdir():  # one video per chat at a time
        if old.is_file():
            old.unlink(missing_ok=True)
        else:
            shutil.rmtree(old, ignore_errors=True)
    await msg.reply_text("📥 Downloading…")
    try:
        tg_file = await media.get_file(read_timeout=300)
    except Exception as e:
        await msg.reply_text(
            f"Couldn't fetch the file ({e}). The public Bot API only allows downloads up to 20 MB; "
            "send a shorter/compressed video or run a local Bot API server (TELEGRAM_API_URL).")
        return
    name = getattr(media, "file_name", None) or "input.mp4"
    dst = work / f"source{Path(name).suffix or '.mp4'}"
    await tg_file.download_to_drive(dst, read_timeout=600)
    s["video"] = str(dst)

    # Caption may carry an instruction.
    words = (msg.caption or "").split()
    if words and words[0].lower().lstrip("/") == "title":
        s["title"] = " ".join(words[1:])[:120] or None
        words = []
    if words and words[0].lower().lstrip("/") == "clip":
        await cmd_clip(update, ctx, words[1:])
    elif words and words[0].lower().lstrip("/") == "analyze":
        await cmd_analyze(update, ctx)
    else:
        rest = words[1:] if words and words[0].lower().lstrip("/") == "auto" else []
        await cmd_auto(update, ctx, rest)


def build_app(token: str) -> Application:
    builder = ApplicationBuilder().token(token).concurrent_updates(True)
    api_url = os.environ.get("TELEGRAM_API_URL")
    if api_url:
        builder = builder.base_url(api_url).base_file_url(api_url.replace("/bot", "/file/bot")).local_mode(True)
    app = builder.build()
    for name, fn in [("start", cmd_help), ("help", cmd_help), ("settings", cmd_settings),
                     ("mode", cmd_mode), ("captions", cmd_captions), ("speed", cmd_speed),
                     ("title", cmd_title), ("auto", cmd_auto), ("clip", cmd_clip),
                     ("analyze", cmd_analyze)]:
        app.add_handler(CommandHandler(name, fn))
    app.add_handler(MessageHandler(
        filters.VIDEO | filters.VIDEO_NOTE | filters.Document.VIDEO, on_video))
    return app


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    token = os.environ.get("TELEGRAM_BOT_TOKEN")
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN (get one from @BotFather).")
    build_app(token).run_polling(allowed_updates=Update.ALL_TYPES)


if __name__ == "__main__":
    main()

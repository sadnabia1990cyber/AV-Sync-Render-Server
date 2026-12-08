"""AV Sync Player public Facebook video extractor API.

Only public Facebook video URLs are accepted. This service does not use
Facebook cookies, account credentials, or bypass private-video permissions.
"""
from __future__ import annotations

import re
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import yt_dlp
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from starlette.background import BackgroundTask

app = FastAPI(title="AV Sync Player Extractor", version="1.1.0")
ALLOWED_HOSTS = {
    "facebook.com", "www.facebook.com", "m.facebook.com",
    "web.facebook.com", "mbasic.facebook.com", "fb.watch",
}


def validate_video_url(raw_url: str) -> str:
    value = raw_url.strip()
    parsed = urlparse(value)
    host = (parsed.hostname or "").lower().rstrip(".")
    allowed = host in ALLOWED_HOSTS or host.endswith(".facebook.com")
    if parsed.scheme not in {"http", "https"} or not allowed:
        raise HTTPException(status_code=400, detail="مسموح بروابط Facebook فقط")
    if parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="الرابط غير صالح")
    return value


def common_options() -> dict:
    return {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "extractor_retries": 1,
        "socket_timeout": 25,
        "cachedir": False,
    }


@app.get("/")
def root():
    return {"service": "AV Sync Player Extractor", "status": "running", "health": "/health"}


@app.get("/health")
def health():
    return {"status": "ok", "service": "AV Sync Player Extractor"}


@app.get("/extract")
def extract(url: str = Query(..., min_length=10, max_length=2048)):
    video_url = validate_video_url(url)
    try:
        with yt_dlp.YoutubeDL(common_options()) as ydl:
            info = ydl.extract_info(video_url, download=False)
        formats = []
        seen: set[tuple[int, str]] = set()
        for item in info.get("formats", []):
            # Return MP4 streams that already contain audio and video.
            if item.get("ext") != "mp4":
                continue
            if item.get("vcodec") in (None, "none") or item.get("acodec") in (None, "none"):
                continue
            height = int(item.get("height") or 0)
            direct_url = item.get("url")
            format_id = str(item.get("format_id") or "")
            if not height or not direct_url or not format_id:
                continue
            key = (height, format_id)
            if key in seen:
                continue
            seen.add(key)
            formats.append({"format_id": format_id, "height": height, "ext": "mp4", "url": direct_url})
        formats.sort(key=lambda item: (item["height"], item["format_id"]), reverse=True)
        return {"title": info.get("title") or "Facebook video", "formats": formats}
    except HTTPException:
        raise
    except Exception as exc:
        message = str(exc).lower()
        if any(word in message for word in ("login", "private", "not available", "requires authentication")):
            raise HTTPException(status_code=422, detail="الفيديو غير متاح للعامة أو يتطلب تسجيل دخول")
        raise HTTPException(status_code=422, detail="تعذر استخراج الفيديو. تأكد أن الرابط عام ومدعوم.")


@app.get("/download")
def download(
    url: str = Query(..., min_length=10, max_length=2048),
    height: int = Query(..., ge=144, le=4320),
):
    video_url = validate_video_url(url)
    temp_dir = tempfile.TemporaryDirectory(prefix="avsync_")
    output_template = str(Path(temp_dir.name) / "video.%(ext)s")
    options = {
        **common_options(),
        "format": f"best[ext=mp4][height<={height}]/best[height<={height}]",
        "merge_output_format": "mp4",
        "outtmpl": output_template,
        "max_filesize": 1024 * 1024 * 1024,
        "overwrites": True,
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            ydl.download([video_url])
        candidates = [p for p in Path(temp_dir.name).glob("video.*") if p.is_file() and p.suffix not in {".part", ".ytdl"}]
        if not candidates:
            raise RuntimeError("No output file was created")
        file_path = max(candidates, key=lambda p: p.stat().st_size)
        safe_name = re.sub(r"[^\w\- ]+", "_", file_path.stem).strip() or "facebook_video"
        return FileResponse(
            file_path,
            media_type="video/mp4",
            filename=f"{safe_name}_{height}p.mp4",
            background=BackgroundTask(temp_dir.cleanup),
        )
    except Exception:
        temp_dir.cleanup()
        raise HTTPException(status_code=422, detail="فشل تجهيز MP4. قد يكون الفيديو غير عام أو تعذر تحويله.")

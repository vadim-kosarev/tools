"""Download VK/Boosty/etc video+audio CDN streams and mux them into one mp4.

Quick start:
  1. Browser DevTools -> Network tab -> record -> open/reload the page, play the
     video and seek to the middle -> right-click the request list -> "Save all as
     HAR with content" -> save the file next to this script.
  2. python download_vk_video.py download

Commands:
  download  fetch --video-url (+ optional --audio-url), or auto-scan a HAR next to
            the script, and merge with ffmpeg
  scan-har  scan a HAR export for candidate video+audio CDN URLs, print job blocks
  list      list commands
  help      show this help
"""

import argparse
import sys
from pathlib import Path

from pydantic import BaseModel, Field

SCRIPT_DIR = Path(__file__).resolve().parent
ENV_PREFIX = "download_vk_video.config."


class Settings(BaseModel):
    """Every field is available as --flag-name and as download_vk_video.config.flag-name."""

    headers_dir: str = Field(".", description="directory with headers-<site>.txt files, relative to the script")
    output_dir: str = Field(".", description="directory for downloaded and merged files, relative to the script")
    ffmpeg_path: str = Field("C:/tools/ffmpeg-9.1-full_build/bin/ffmpeg.exe",
                              description="path to ffmpeg.exe, falls back to PATH if missing")
    auto_transcode: bool = Field(
        False, description="when the downloaded video is WebM (vp8/vp9/av1), re-encode it to H.264 so players "
                            "that can't decode vp8/vp9/av1 (most smart TVs) can show it; off always stream-copies")
    timeout: float = Field(30.0, description="per-request timeout in seconds")
    retries: int = Field(5, ge=0, description="retries per stream before giving up")
    retry_backoff: float = Field(2.0, ge=0, description="base delay in seconds for exponential backoff between retries")
    chunk_size: int = Field(1_048_576, ge=1, description="download chunk size in bytes")
    full_range_bytes: int = Field(
        2_000_000_000, ge=0,
        description="rewrite a captured URL's bytes=start-end query param to 0-this, to fetch the whole "
                     "stream instead of the one chunk the player happened to request; 0 disables it")
    har_glob: str = Field(
        "*.har", description="when no video/audio URL is given, auto-pick the newest file matching this "
                              "glob next to the script and scan it for candidate URLs")


def add_setting_flags(parser: argparse.ArgumentParser) -> None:
    for name, field in Settings.model_fields.items():
        parser.add_argument(
            f"--{name.replace('_', '-')}",
            dest=name,
            default=None,
            help=f"{field.description} (default: {field.default})".replace("%", "%%"),
        )


def load_settings(args: argparse.Namespace) -> Settings:
    import os

    values: dict[str, str] = {}
    for name in Settings.model_fields:
        cli_value = getattr(args, name, None)
        env_value = os.getenv(ENV_PREFIX + name.replace("_", "-"))
        value = cli_value if cli_value is not None else env_value
        if value is not None:
            values[name] = value
    return Settings.model_validate(values)


def _build_parser() -> argparse.ArgumentParser:
    from rich_argparse import RawDescriptionRichHelpFormatter

    parser = argparse.ArgumentParser(
        prog="download_vk_video.py", description=__doc__, formatter_class=RawDescriptionRichHelpFormatter)
    parser.add_argument("--debug", action="store_true", help="DEBUG log level")
    parser.add_argument("--env", default=None, help="path to the .env file")

    subparsers = parser.add_subparsers(dest="command")
    subparsers.add_parser("help", help="show this help")
    subparsers.add_parser("list", help="list commands")

    scan_parser = subparsers.add_parser(
        "scan-har", help="scan a HAR export for candidate video+audio CDN URLs")
    scan_parser.add_argument("har_file", type=Path, help="path to the exported .har file")

    download_parser = subparsers.add_parser(
        "download", help="download video+audio streams and mux them into one mp4")
    download_parser.add_argument("--site", default=None,
                                  help="picks headers-<site>.txt for the request headers (default: from --job-file)")
    download_parser.add_argument("--video-url", default=None,
                                  help="direct CDN URL of the video stream (default: from --job-file)")
    download_parser.add_argument("--audio-url", default=None,
                                  help="direct CDN URL of the audio stream, omit if the video already has audio "
                                       "(default: from --job-file)")
    download_parser.add_argument("--output", default=None,
                                  help="output file name, without extension (default: site + id from the video URL)")
    download_parser.add_argument("--job-file", type=Path, default=None,
                                  help="ini file with [job] site/video-url/audio-url/output "
                                       "(default: job.ini next to the script)")
    download_parser.add_argument("--har-file", type=Path, default=None,
                                  help="HAR file to auto-scan when no video/audio URL is given "
                                       "(default: newest file matching --har-glob next to the script)")
    download_parser.add_argument("--headers-file", type=Path, default=None,
                                  help="headers file (default: headers-<site>.txt next to the script)")
    download_parser.add_argument("--force", action="store_true", help="redownload and remux even if files exist")
    download_parser.add_argument("--keep-parts", action="store_true",
                                  help="keep the intermediate .VIDEO/.AUDIO files after muxing")
    add_setting_flags(download_parser)

    return parser


if __name__ == "__main__":
    _parser = _build_parser()
    _args = _parser.parse_args()
    if _args.command in (None, "help"):
        _parser.print_help()
        sys.exit(0)
    if _args.command == "list":
        print("download")
        print("scan-har")
        sys.exit(0)

import asyncio
import configparser
import json
import logging
import os
import re
import shutil
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from urllib.parse import parse_qs, unquote, urlencode, urlparse, urlunparse

import httpx
from dotenv import load_dotenv

logger = logging.getLogger("download_vk_video")


class UptimeFilter(logging.Filter):
    def __init__(self) -> None:
        super().__init__()
        self._started = time.time()

    def filter(self, record: logging.LogRecord) -> bool:
        elapsed = max(record.created - self._started, 0.0)
        hours, rest = divmod(elapsed, 3600)
        minutes, seconds = divmod(rest, 60)
        record.uptime = f"+{int(hours):02d}:{int(minutes):02d}:{seconds:06.3f}"
        return True


def setup_logging(debug: bool) -> None:
    level = "DEBUG" if debug else os.getenv("LOG_LEVEL", "INFO").upper()
    log_dir = SCRIPT_DIR / "logs"
    log_dir.mkdir(exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.StreamHandler(),
        RotatingFileHandler(log_dir / f"{Path(__file__).stem}.log", maxBytes=5 * 1024 * 1024,
                             backupCount=7, encoding="utf-8"),
    ]
    formatter = logging.Formatter("%(asctime)s %(uptime)s %(levelname)s %(name)s: %(message)s")
    uptime = UptimeFilter()
    for handler in handlers:
        handler.setFormatter(formatter)
        handler.addFilter(uptime)
    logging.basicConfig(level=getattr(logging, level, logging.INFO), handlers=handlers)


def load_job(path: Path) -> dict[str, str]:
    if not path.is_file():
        return {}
    parser = configparser.ConfigParser()
    parser.read(path, encoding="utf-8")
    return dict(parser["job"]) if "job" in parser else {}


def video_id_from_url(video_url: str) -> str | None:
    values = parse_qs(urlparse(video_url).query).get("id")
    return values[0] if values else None


def widen_byte_range(url: str, full_range_bytes: int) -> str:
    """The player requests a stream in small bytes=start-end chunks, growing as it plays.
    A captured URL only covers the one chunk the browser happened to fetch; widen it to
    bytes=0-full_range_bytes so a single request pulls the whole stream, the way CDN
    signatures here tolerate (the range isn't part of what's signed)."""
    if full_range_bytes <= 0:
        return url
    parts = urlparse(url)
    query = parse_qs(parts.query, keep_blank_values=True)
    if "bytes" not in query:
        return url
    query["bytes"] = [f"0-{full_range_bytes}"]
    new_query = urlencode(query, doseq=True)
    return urlunparse(parts._replace(query=new_query))


def parse_headers(path: Path) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        name, _, value = line.partition(":")
        headers[name.strip()] = value.strip()
    return headers


def resolve_ffmpeg(configured_path: str) -> str:
    if Path(configured_path).is_file():
        return configured_path
    found = shutil.which("ffmpeg")
    if found:
        return found
    raise RuntimeError(f"ffmpeg not found at {configured_path} or on PATH")


async def download_stream(
    client: httpx.AsyncClient,
    url: str,
    dest: Path,
    *,
    retries: int,
    retry_backoff: float,
    chunk_size: int,
    force: bool,
) -> None:
    if dest.exists() and not force:
        logger.info("skip %s, already exists", dest.name)
        return

    part = dest.with_suffix(dest.suffix + ".part")
    attempt = 0
    while True:
        attempt += 1
        try:
            downloaded = 0
            async with client.stream("GET", url) as response:
                response.raise_for_status()
                total = int(response.headers.get("content-length", 0))
                with part.open("wb") as fh:
                    async for chunk in response.aiter_bytes(chunk_size):
                        fh.write(chunk)
                        downloaded += len(chunk)
                        if total:
                            logger.debug("%s: %.1f%%", dest.name, downloaded / total * 100)
            part.replace(dest)
            logger.info("downloaded %s (%d bytes)", dest.name, downloaded)
            return
        except (httpx.HTTPError, OSError) as exc:
            if attempt > retries:
                raise
            delay = retry_backoff * (2 ** (attempt - 1))
            logger.warning("retry %d/%d for %s after error: %s (wait %.1fs)",
                            attempt, retries, dest.name, exc, delay)
            await asyncio.sleep(delay)


WEBM_MAGIC = b"\x1a\x45\xdf\xa3"


def is_webm(path: Path) -> bool:
    """WebM/Matroska (EBML header) almost always carries VP8/VP9/AV1, codecs most smart
    TVs can't decode even when the bytes are put in an .mp4 container; detect from the
    file's own magic bytes rather than trusting the extension we gave it on download."""
    try:
        with path.open("rb") as fh:
            return fh.read(4) == WEBM_MAGIC
    except OSError:
        return False


async def merge_streams(ffmpeg_path: str, inputs: list[Path], output: Path, *, force: bool,
                         transcode_video: bool) -> None:
    if output.exists() and not force:
        logger.info("skip merge, %s already exists", output.name)
        return

    part = output.with_suffix(output.suffix + ".part")
    container_format = output.suffix.lstrip(".") or "mp4"
    command = [ffmpeg_path, "-y"]
    for path in inputs:
        command += ["-i", str(path)]
    if transcode_video:
        command += ["-c:v", "libx264", "-preset", "medium", "-crf", "20", "-pix_fmt", "yuv420p"]
    else:
        command += ["-c:v", "copy"]
    command += ["-c:a", "copy", "-f", container_format, str(part)]

    logger.info("merging into %s%s", output.name, " (re-encoding video to H.264)" if transcode_video else "")
    process = await asyncio.create_subprocess_exec(
        *command, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    _, stderr = await process.communicate()
    if process.returncode != 0:
        part.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg failed ({process.returncode}): {stderr.decode(errors='replace')[-2000:]}")
    part.replace(output)
    logger.info("merged %s", output.name)


CDN_HOST_RE = re.compile(r"(^|\.)(mycdn\.me|okcdn\.ru)$", re.IGNORECASE)
CONTENT_RANGE_TOTAL_RE = re.compile(r"/(\d+)\s*$")
TITLE_TRACKER_HOSTS = {"top-fwz1.mail.ru"}
INVALID_FILENAME_CHARS_RE = re.compile(r'[\\/:*?"<>|]')


def sanitize_filename(name: str) -> str:
    return INVALID_FILENAME_CHARS_RE.sub("_", name).strip()


def extract_tracker_titles(entries: list[dict]) -> list[tuple[datetime, str]]:
    """Analytics beacons (e.g. mail.ru's top-fwz1 "top100" counter) carry the page title
    in their query string; the HAR has no other reliable source for it (the page's own
    document/API responses are usually not captured with "Save all as HAR with content")."""
    titles = []
    for entry in entries:
        url = entry["request"]["url"]
        if (urlparse(url).hostname or "") not in TITLE_TRACKER_HOSTS:
            continue
        query = urlparse(url).query
        params = dict(p.split("=", 1) for p in query.split(";") if "=" in p)
        title = unquote(params.get("title", "")).strip()
        if title:
            titles.append((datetime.fromisoformat(entry["startedDateTime"].replace("Z", "+00:00")), title))
    return titles


def scan_har(path: Path) -> dict[str, dict]:
    """HAR sees every frame on the page (unlike page-JS hooks, which miss iframes),
    and carries the real response Content-Type/Content-Range headers, so it classifies
    video/audio and picks the best-quality rendition more reliably than a console script."""
    entries = json.loads(path.read_text(encoding="utf-8"))["log"]["entries"]
    tracker_titles = extract_tracker_titles(entries)

    candidates: dict[tuple[str, str, str], dict] = {}
    for entry in entries:
        request, response = entry["request"], entry["response"]
        url = request["url"]
        if not CDN_HOST_RE.search(urlparse(url).hostname or ""):
            continue

        resp_headers = {h["name"].lower(): h["value"] for h in response.get("headers", [])}
        content_type = resp_headers.get("content-type", "")
        if content_type.startswith("video/"):
            kind = "video"
        elif content_type.startswith("audio/"):
            kind = "audio"
        else:
            continue

        query = parse_qs(urlparse(url).query)
        video_id = (query.get("id") or ["unknown"])[0]
        variant = (query.get("type") or ["0"])[0]

        req_headers = {h["name"].lower(): h["value"] for h in request.get("headers", [])}
        referer = req_headers.get("referer") or req_headers.get("origin") or ""
        site = (urlparse(referer).hostname or "unknown").split(".")[0]

        range_match = CONTENT_RANGE_TOTAL_RE.search(resp_headers.get("content-range", ""))
        total_size = int(range_match.group(1)) if range_match else 0

        started = datetime.fromisoformat(entry["startedDateTime"].replace("Z", "+00:00"))
        key = (video_id, kind, variant)
        prev = candidates.get(key)
        if prev is None or total_size > prev["total_size"]:
            candidates[key] = {"id": video_id, "site": site, "kind": kind, "variant": variant,
                                "total_size": total_size, "url": url, "started": started}

    by_id: dict[str, dict] = {}
    for item in candidates.values():
        bucket = by_id.setdefault(item["id"], {"site": item["site"], "video": [], "audio": [], "started": item["started"]})
        bucket[item["kind"]].append(item)
        bucket["started"] = min(bucket["started"], item["started"])
    for bucket in by_id.values():
        bucket["video"].sort(key=lambda it: it["total_size"], reverse=True)
        bucket["audio"].sort(key=lambda it: it["total_size"], reverse=True)
        bucket["title"] = None
        if tracker_titles:
            _, bucket["title"] = min(tracker_titles, key=lambda t: abs((t[0] - bucket["started"]).total_seconds()))
    return by_id


def cmd_scan_har(path: Path) -> None:
    by_id = scan_har(path)
    if not by_id:
        print(f"no video/audio CDN entries found in {path}")
        return

    for video_id, bucket in by_id.items():
        print(f"\n--- id {video_id} ({bucket['site']}) ---")
        if bucket["title"]:
            print(f"# title: {bucket['title']}")
        print("[job]")
        print(f"site = {bucket['site']}")
        if bucket["video"]:
            best = bucket["video"][0]
            print(f"# chosen video: type={best['variant']} size={best['total_size'] or 'unknown'}")
            print(f"video-url = {best['url']}")
        if bucket["audio"]:
            best = bucket["audio"][0]
            print(f"# chosen audio: type={best['variant']} size={best['total_size'] or 'unknown'}")
            print(f"audio-url = {best['url']}")
        for extra in bucket["video"][1:]:
            print(f"# video type={extra['variant']} size={extra['total_size']}: {extra['url']}")
        for extra in bucket["audio"][1:]:
            print(f"# audio type={extra['variant']} size={extra['total_size']}: {extra['url']}")


def find_newest_har(glob_pattern: str) -> Path | None:
    matches = sorted(SCRIPT_DIR.glob(glob_pattern), key=lambda p: p.stat().st_mtime, reverse=True)
    return matches[0] if matches else None


async def run_job(
    settings: Settings,
    ffmpeg_path: str,
    *,
    site: str,
    video_url: str | None,
    audio_url: str | None,
    output: str | None,
    force: bool,
    keep_parts: bool,
    headers_file_override: Path | None,
) -> None:
    if not output:
        seed_url = video_url or audio_url
        output = f"{site}_{video_id_from_url(seed_url) or int(time.time())}"

    if video_url:
        video_url = widen_byte_range(video_url, settings.full_range_bytes)
    if audio_url:
        audio_url = widen_byte_range(audio_url, settings.full_range_bytes)

    headers_file = headers_file_override or (SCRIPT_DIR / settings.headers_dir / f"headers-{site}.txt")
    if not headers_file.is_file():
        raise FileNotFoundError(f"headers file not found: {headers_file}")
    headers = parse_headers(headers_file)

    output_dir = SCRIPT_DIR / settings.output_dir
    output_dir.mkdir(parents=True, exist_ok=True)

    video_path = output_dir / f"{output}.VIDEO.webm" if video_url else None
    audio_path = output_dir / f"{output}.AUDIO.webm" if audio_url else None
    final_ext = ".mp4" if video_url else ".m4a"
    final_path = output_dir / f"{output}.FINAL{final_ext}"

    if final_path.exists() and not force:
        logger.info("%s already exists, nothing to do", final_path.name)
        return

    async with httpx.AsyncClient(headers=headers, timeout=settings.timeout, follow_redirects=True) as client:
        tasks = []
        if video_path is not None:
            tasks.append(download_stream(client, video_url, video_path,
                                          retries=settings.retries, retry_backoff=settings.retry_backoff,
                                          chunk_size=settings.chunk_size, force=force))
        if audio_path is not None:
            tasks.append(download_stream(client, audio_url, audio_path,
                                          retries=settings.retries, retry_backoff=settings.retry_backoff,
                                          chunk_size=settings.chunk_size, force=force))
        await asyncio.gather(*tasks)

    inputs = [path for path in (video_path, audio_path) if path is not None]
    transcode_video = bool(video_path and settings.auto_transcode and is_webm(video_path))
    await merge_streams(ffmpeg_path, inputs, final_path, force=force, transcode_video=transcode_video)

    if not keep_parts:
        for path in inputs:
            path.unlink(missing_ok=True)

    logger.info("done: %s", final_path)


async def cmd_download(settings: Settings, args: argparse.Namespace) -> None:
    job_file = args.job_file or (SCRIPT_DIR / "job.ini")
    job = load_job(job_file)

    site = args.site or job.get("site")
    video_url = args.video_url or job.get("video-url")
    audio_url = args.audio_url or job.get("audio-url")
    output = args.output or job.get("output")

    ffmpeg_path = resolve_ffmpeg(settings.ffmpeg_path)

    if video_url or audio_url:
        if not site:
            raise ValueError(f"site is required: pass --site or set site= in {job_file}")
        await run_job(settings, ffmpeg_path, site=site, video_url=video_url, audio_url=audio_url,
                      output=output, force=args.force, keep_parts=args.keep_parts,
                      headers_file_override=args.headers_file)
        return

    har_path = args.har_file or find_newest_har(settings.har_glob)
    if har_path is None:
        raise ValueError(
            f"video or audio URL is required: pass --video-url/--audio-url, set them in {job_file}, "
            f"or drop a HAR file (pattern {settings.har_glob!r}) next to the script")

    logger.info("no explicit URLs given, scanning %s", har_path)
    by_id = scan_har(har_path)
    if not by_id:
        raise ValueError(f"no video/audio CDN entries found in {har_path}")

    failures = 0
    for video_id, bucket in by_id.items():
        job_site = site or bucket["site"]
        job_video_url = bucket["video"][0]["url"] if bucket["video"] else None
        job_audio_url = bucket["audio"][0]["url"] if bucket["audio"] else None
        if not job_video_url and not job_audio_url:
            continue
        job_output = f"{job_site}_{sanitize_filename(bucket['title'])}" if bucket["title"] else None
        try:
            await run_job(settings, ffmpeg_path, site=job_site, video_url=job_video_url,
                          audio_url=job_audio_url, output=job_output, force=args.force,
                          keep_parts=args.keep_parts, headers_file_override=args.headers_file)
        except Exception:
            failures += 1
            logger.exception("job for id %s failed", video_id)

    if failures:
        raise RuntimeError(f"{failures}/{len(by_id)} jobs from {har_path} failed, see the log above")


if __name__ == "__main__":
    if _args.command == "scan-har":
        cmd_scan_har(_args.har_file)
        sys.exit(0)

    load_dotenv(_args.env or SCRIPT_DIR / ".env", override=False)
    setup_logging(_args.debug)
    settings = load_settings(_args)
    try:
        asyncio.run(cmd_download(settings, _args))
    except KeyboardInterrupt:
        logger.warning("interrupted")
        sys.exit(130)
    except Exception:
        logger.exception("download failed")
        sys.exit(1)

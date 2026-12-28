"""One-off: re-fetch DASH manifests directly (bypassing HAR body capture) and
extract best video/audio CDN URLs per id.

DevTools' HAR export only keeps a response body in memory for a limited
number of recent requests, so when many videos are captured in one session,
only the last one or two DASH manifest bodies actually make it into the
exported HAR. But the manifest *request URL* (with its signature) is still
recorded for every one of them, and that signed URL usually stays valid for
days (see its expires= query param) - so instead of depending on the HAR's
captured body, just re-request each manifest URL directly over HTTP.

Namespace note: different renditions of this CDN serve MPD XML with different
namespace casing (urn:mpeg:dash:schema:mpd:2011 vs ...DASH:schema:MPD:2011),
so this parses by local tag name instead of a fixed namespace.
"""
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

import httpx


def parse_headers(path: Path) -> dict[str, str]:
    headers: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        name, _, value = line.partition(":")
        headers[name.strip()] = value.strip()
    # httpx can't decode brotli without the optional 'brotli' package installed;
    # drop it from the offered encodings so the CDN falls back to gzip/deflate.
    if "Accept-Encoding" in headers:
        headers["Accept-Encoding"] = "gzip, deflate"
    return headers


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def best_from_manifest(xml_text: str):
    root = ET.fromstring(xml_text)
    best_video, best_video_height = None, -1
    best_audio, best_audio_bw = None, -1
    for adapt in root.iter():
        if local(adapt.tag) != "AdaptationSet":
            continue
        for rep in adapt:
            if local(rep.tag) != "Representation":
                continue
            burl, size_bytes = None, 0
            for child in rep:
                if local(child.tag) == "BaseURL":
                    burl = child.text
                elif local(child.tag) == "SupplementalProperty":
                    size_bytes = int(child.get("value", 0))
            if rep.get("height"):
                height = int(rep.get("height", 0))
                if height > best_video_height:
                    best_video_height = height
                    best_video = (burl, size_bytes, height, rep.get("bandwidth"))
            elif rep.get("audioSamplingRate") or "audio" in (adapt.get("mimeType") or ""):
                bw = int(rep.get("bandwidth", 0))
                if bw > best_audio_bw:
                    best_audio_bw = bw
                    best_audio = (burl, size_bytes, bw)
    return best_video, best_audio


def main(har_path: str) -> None:
    headers = parse_headers(Path(__file__).parent / "headers-vkvideo.txt")
    data = json.loads(Path(har_path).read_text(encoding="utf-8"))

    manifest_urls: dict[str, str] = {}
    for entry in data["log"]["entries"]:
        if entry["response"].get("content", {}).get("mimeType") != "application/dash+xml":
            continue
        req_url = entry["request"]["url"]
        m = re.search(r"[?&]id=(\d+)", req_url)
        if m:
            manifest_urls[m.group(1)] = req_url

    with httpx.Client(headers=headers, timeout=30.0) as client:
        for video_id, req_url in manifest_urls.items():
            parsed = urlparse(req_url)
            base = f"{parsed.scheme}://{parsed.netloc}"
            print(f"\n--- id {video_id} ---")
            try:
                resp = client.get(req_url)
                resp.raise_for_status()
            except httpx.HTTPError as exc:
                print(f"# FAILED to fetch manifest: {exc!r}")
                continue
            best_video, best_audio = best_from_manifest(resp.text)
            if best_video:
                url, size, height, bw = best_video
                print(f"# video height={height} bandwidth={bw} size={size}")
                print(f"video-url = {base}{url}")
            else:
                print("# no video representation found")
            if best_audio:
                url, size, bw = best_audio
                print(f"# audio bandwidth={bw} size={size}")
                print(f"audio-url = {base}{url}")
            else:
                print("# no audio representation found")


if __name__ == "__main__":
    main(sys.argv[1])

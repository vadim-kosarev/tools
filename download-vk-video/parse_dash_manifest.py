"""One-off: extract best video/audio CDN URLs per id from DASH manifests embedded in a HAR.

vkvideo's CDN (okcdn.ru/mycdn.me) serves a small DASH MPD manifest (mimeType
application/dash+xml) listing every quality Representation with its exact
size-bytes and the "type=" query param that selects it - this is more reliable
than guessing the best rendition from Content-Range headers (which this CDN
doesn't send on its chunked responses).
"""
import json
import re
import sys
from pathlib import Path
from urllib.parse import urlparse
import xml.etree.ElementTree as ET

NS = {"d": "urn:mpeg:dash:schema:mpd:2011"}


def main(har_path: str) -> None:
    data = json.loads(Path(har_path).read_text(encoding="utf-8"))
    for entry in data["log"]["entries"]:
        content = entry["response"].get("content", {})
        if content.get("mimeType") != "application/dash+xml" or not content.get("text"):
            continue
        req_url = entry["request"]["url"]
        parsed = urlparse(req_url)
        base = f"{parsed.scheme}://{parsed.netloc}"
        video_id = None
        m = re.search(r"[?&]id=(\d+)", req_url)
        if m:
            video_id = m.group(1)

        root = ET.fromstring(content["text"])
        best_video, best_video_height = None, -1
        best_audio, best_audio_bw = None, -1
        for adapt in root.iter("{urn:mpeg:dash:schema:mpd:2011}AdaptationSet"):
            for rep in adapt.findall("d:Representation", NS):
                burl = rep.find("d:BaseURL", NS)
                size_el = rep.find("d:SupplementalProperty", NS)
                size_bytes = int(size_el.get("value")) if size_el is not None else 0
                if rep.get("mimeType") == "video/mp4" or rep.get("height"):
                    height = int(rep.get("height", 0))
                    if height > best_video_height:
                        best_video_height = height
                        best_video = (burl.text, size_bytes, height, rep.get("bandwidth"))
                elif "audio" in (adapt.get("mimeType") or "") or rep.get("audioSamplingRate"):
                    bw = int(rep.get("bandwidth", 0))
                    if bw > best_audio_bw:
                        best_audio_bw = bw
                        best_audio = (burl.text, size_bytes, bw)

        print(f"\n--- id {video_id} ---")
        if best_video:
            url, size, height, bw = best_video
            print(f"# video height={height} bandwidth={bw} size={size}")
            print(f"video-url = {base}{url}")
        if best_audio:
            url, size, bw = best_audio
            print(f"# audio bandwidth={bw} size={size}")
            print(f"audio-url = {base}{url}")


if __name__ == "__main__":
    main(sys.argv[1])

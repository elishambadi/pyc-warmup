"""Helpers for reading YouTube video identifiers out of user supplied links."""

import re
from urllib.parse import parse_qs, urlparse

# YouTube IDs are always 11 characters from this alphabet.
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_PATH_PREFIXES = ("embed", "shorts", "live", "v")


def extract_youtube_id(value):
    """Return the 11 character video id for a YouTube URL, or '' if not one.

    Accepts watch links, youtu.be short links, embed/shorts/live paths, links
    with extra query parameters, and a bare video id.
    """
    if not value or not isinstance(value, str):
        return ""

    candidate = value.strip()

    # A bare video id is convenient when pasting from the YouTube studio.
    if _VIDEO_ID_RE.match(candidate):
        return candidate

    if "://" not in candidate:
        candidate = "https://" + candidate

    try:
        parsed = urlparse(candidate)
    except ValueError:
        return ""

    host = (parsed.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    if host.startswith("m."):
        host = host[2:]

    is_youtube = host in {"youtube.com", "youtube-nocookie.com"} or host.endswith(
        (".youtube.com", ".youtube-nocookie.com")
    )
    is_short_link = host == "youtu.be"

    if not is_youtube and not is_short_link:
        return ""

    if is_short_link:
        video_id = parsed.path.strip("/").split("/")[0]
        return video_id if _VIDEO_ID_RE.match(video_id) else ""

    query_id = parse_qs(parsed.query).get("v", [""])[0]
    if _VIDEO_ID_RE.match(query_id or ""):
        return query_id

    parts = [part for part in parsed.path.split("/") if part]
    if parts and parts[0] in _PATH_PREFIXES and len(parts) > 1:
        video_id = parts[1]
        if _VIDEO_ID_RE.match(video_id):
            return video_id

    return ""

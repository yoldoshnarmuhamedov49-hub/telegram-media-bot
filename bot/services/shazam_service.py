import subprocess

from shazamio import Shazam

shazam = Shazam()

FFMPEG_CUT_DURATION = 15


def cut_audio(src_path: str, dst_path: str, duration: int = FFMPEG_CUT_DURATION) -> None:
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            src_path,
            "-ss",
            "0",
            "-t",
            str(duration),
            "-acodec",
            "libmp3lame",
            "-ar",
            "44100",
            "-ac",
            "2",
            dst_path,
        ],
        check=True,
        capture_output=True,
    )


async def recognize(path: str):
    try:
        result = await shazam.recognize(path)
    except Exception:
        return None
    if not isinstance(result, dict):
        return None
    tracks = result.get("tracks")
    if not tracks:
        return None
    best = tracks[0] if isinstance(tracks, list) else tracks
    if not isinstance(best, dict):
        return None
    title = best.get("title") or ""
    performer = best.get("subtitle") or best.get("artist") or best.get("performer") or ""
    duration = best.get("duration") or 0
    return {
        "title": str(title),
        "performer": str(performer),
        "duration": int(duration or 0),
    }

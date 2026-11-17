"""Render the Phase 8A LinkedIn showcase cut (60-90 s) from local evidence only.

Inputs are the cards from ``frontend/demo/render-video-cards.mjs`` run with
``frontend/demo/video/linkedin-storyboard.json``; they are captured from the local static demo.
Narration uses macOS ``say``; encoding uses local FFmpeg. No network, agent or paid call.
Output stays in the directory passed on the command line, which must be outside Git.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from render_final_video import render_audio, render_video, run, write_subtitles  # noqa: E402

NAME = "CloudPilot-Investigator-linkedin-1080p"


def inside_git(path: Path) -> bool:
    """True when path or any ancestor holds a .git entry; fails closed for a missing directory."""
    if not path.is_dir():
        raise SystemExit(f"Output directory does not exist: {path}")
    return any((parent / ".git").exists() for parent in (path, *path.parents))


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python scripts/render_linkedin_video.py /absolute/output-directory")
    output = Path(sys.argv[1]).resolve()
    if inside_git(output):
        raise SystemExit("Refusing to render inside a Git checkout; choose a private directory")
    scenes = json.loads((output / "scene-data.json").read_text(encoding="utf-8"))
    total = sum(scene["duration"] for scene in scenes)
    if not 60 <= total <= 90:
        raise ValueError(f"LinkedIn cut must last 60-90 seconds, not {total}")
    audio = output / "audio"
    audio.mkdir(parents=True, exist_ok=True)
    narration = render_audio(scenes, output, audio)
    subtitles = write_subtitles(scenes, audio, output, name=f"{NAME}.en.srt")
    silent = render_video(scenes, output)
    final = output / f"{NAME}.mp4"
    run("ffmpeg", "-y", "-hide_banner", "-loglevel", "error", "-i", str(silent),
        "-i", str(narration), "-i", str(subtitles), "-map", "0:v", "-map", "1:a", "-map", "2:s",
        "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-c:s", "mov_text",
        "-metadata:s:s:0", "language=eng", "-disposition:s:0", "default", "-t", str(total),
        "-map_metadata", "-1", "-movflags", "+faststart", str(final))
    print(final)


if __name__ == "__main__":
    main()

"""Picture review: images, carousel slides and sampled video frames go to a vision reviewer.

Verdict is PASS or HOLD. A HOLD blocks the post (the gate calls :func:`review_media`). If nothing could look at
the pictures (no vision reviewer configured, ffmpeg missing, every reviewer failed, a reply that does not
describe each picture) the result is an unreviewed HOLD, never a PASS.

Set the reviewers in ``review.picture.reviewers`` (for example ``["model:openai/gpt-4o", "codex"]``). Left
unset, a real install has none, so posts with local media are held until you choose a vision model. (Demo mode
uses the demo reviewer.) ``review.pictures.enabled: false`` turns picture review off.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Sequence

from .. import config
from . import audit, reviewers, rubrics, tech_review
from .tech_review import Review

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi"}
MAX_IMAGES = 16


class PictureReviewError(RuntimeError):
    pass


def enabled() -> bool:
    return bool(config.load().get("review.pictures.enabled", True))


def frame_count() -> int:
    try:
        return max(2, min(12, int(config.load().get("review.pictures.frames") or 8)))
    except (TypeError, ValueError):
        return 8


def _run(cmd: list[str], timeout: float = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)


def video_frames(video: str | Path, out_dir: str | Path, n: int | None = None) -> list[Path]:
    """``n`` frames spread evenly across the video as JPEG, 768 px wide. Needs ffmpeg (looked up lazily)."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise PictureReviewError("ffmpeg is not installed, so video frames cannot be sampled")
    n = n or frame_count()
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    dur = 0.0
    ffprobe = shutil.which("ffprobe")
    if ffprobe:
        try:
            dur = float(_run([ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                              str(video)]).stdout.strip() or 0)
        except (ValueError, subprocess.SubprocessError, OSError):
            dur = 0.0
    dur = dur or 30.0
    frames: list[Path] = []
    for i in range(n):
        t = dur * (i + 0.5) / n
        f = out_dir / f"frame_{i + 1:02d}_{t:05.1f}s.jpg"
        try:
            _run([ffmpeg, "-y", "-loglevel", "error", "-ss", f"{t:.2f}", "-i", str(video), "-frames:v", "1",
                  "-vf", "scale=768:-2", "-q:v", "3", str(f)])
        except (subprocess.SubprocessError, OSError):
            continue
        if f.exists() and f.stat().st_size:
            frames.append(f)
    if not frames:
        raise PictureReviewError("no frames could be taken from the video")
    return frames


def review_images(kind: str, images: Sequence[str | Path], context: str = "", *, label: str = "",
                  timeout: float | None = None) -> Review:
    """Review pictures. ``kind``: ``images`` (default) or ``frames``. Never raises; fails closed."""
    t0 = time.time()
    imgs = [Path(i) for i in images if Path(i).is_file() and Path(i).suffix.lower() in IMAGE_EXT][:MAX_IMAGES]
    if not imgs:
        out = tech_review.unreviewed(context, ["no readable images were given"], "picture reviewer")
        out.reviewer = "none"
    else:
        names = [f"image_{n + 1}{p.suffix.lower()}" for n, p in enumerate(imgs)]
        rubric = rubrics.picture_rubric(kind)

        def system_for(r: reviewers.Reviewer) -> str:
            return tech_review.PICTURE_SYSTEM.format(rubric=rubric, names=", ".join(names),
                                                     context=(context or "(not given)")[:6000],
                                                     rules=tech_review._rules_for(r))

        def check(res: dict[str, Any], r: reviewers.Reviewer) -> dict[str, Any]:
            # A model that cannot see would still answer PASS. Require a line for every picture.
            if not config.load().demo and len(res.get("checked") or []) < len(imgs):
                raise reviewers.ReviewerError(f"{r.key}: did not describe each of the {len(imgs)} pictures")
            return res

        try:
            chain = reviewers.build_chain("picture")
        except Exception as exc:  # noqa: BLE001
            chain = []
            errs = [f"config: {exc.__class__.__name__}"]
        else:
            errs = []
        if not chain:
            errs.append("no picture reviewer is configured (set review.picture.reviewers to a vision model)")
        prompt = "Images, in order: " + ", ".join(names) + ". Review them now."
        res, who, errors = tech_review.run_chain(chain, system_for, prompt, images=imgs,
                                                 deadline=t0 + (timeout or tech_review.timeout_s() * 2), check=check)
        errors = errs + errors
        if res is None or who is None:
            out = tech_review.unreviewed(context, errors, "picture reviewer")
        else:
            out = Review(res["verdict"], tech_review._notes(res), context, res["issues"], who.key + "-vision",
                         False, 0.0, errors)
    out.seconds = round(time.time() - t0, 1)
    audit.write({"kind": f"picture:{kind}", "label": label, "verdict": out.verdict, "issues": out.issues,
                 "reviewer": out.reviewer, "unreviewed": out.unreviewed, "seconds": out.seconds,
                 "images": [str(i) for i in imgs]})
    return out


def review_media(paths: Sequence[str | Path], context: str = "", *, label: str = "") -> Review | None:
    """Review the local pictures and videos of a post together. None when there is nothing to look at."""
    files = [Path(p) for p in paths if Path(p).is_file()]
    if not files:
        return None
    images = [p for p in files if p.suffix.lower() in IMAGE_EXT]
    videos = [p for p in files if p.suffix.lower() in VIDEO_EXT]
    other = [p for p in files if p not in images and p not in videos]
    if not images and not videos:
        return None  # only documents or audio: nothing a picture reviewer can judge
    with tempfile.TemporaryDirectory() as tmp:
        try:
            frames: list[Path] = []
            for n, v in enumerate(videos):
                frames += video_frames(v, Path(tmp) / f"v{n}")[: max(2, MAX_IMAGES // max(1, len(videos)))]
        except PictureReviewError as exc:
            out = tech_review.unreviewed(context, [str(exc)], "picture reviewer")
            audit.write({"kind": "picture:frames", "label": label, "verdict": "HOLD", "unreviewed": True,
                         "issues": out.issues})
            return out
        kind = "frames" if videos else "images"
        out = review_images(kind, (images + frames)[:MAX_IMAGES], context, label=label)
    if other and out.verdict == "PASS":
        out.notes = (out.notes + f" ({len(other)} other attachment(s) not picture-reviewed)").strip()
    return out

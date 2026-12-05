"""ffmpeg assembly: per-scene animated clips -> crossfaded timeline + audio mix."""
from __future__ import annotations

import math
import os
import subprocess
from pathlib import Path

FPS = int(os.environ.get("MUZAKIR_FPS", "25"))
W, H = 1280, 720
TRANSITION = float(os.environ.get("MUZAKIR_TRANSITION", "0.45"))
PRESET = os.environ.get("MUZAKIR_PRESET", "ultrafast")
CRF = os.environ.get("MUZAKIR_CRF", "26")
MOTION = os.environ.get("MUZAKIR_MOTION", "zoompan")   # zoompan | scale | none
TRANSITIONS = ("fade", "smoothup", "fade", "smoothleft", "fade", "circleopen")


def _run(args: list[str], label: str = "") -> None:
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = (proc.stderr or "")[-1200:]
        raise RuntimeError(f"ffmpeg failed ({label}): {tail}")


def render_clip(layers: dict, duration: float, out: Path, index: int = 0) -> None:
    """One scene: slow Ken-Burns on the background, text slides up + fades,
    chrome (wordmark/progress) fades in once.

    Frames come from `loop` (one PNG decode, then in-memory repeats) and every
    layer is blended as yuva420p - a full-frame RGBA overlay per frame is ~3x
    slower on a small host.
    """
    d = max(0.8, float(duration))
    n = int(math.ceil(d * FPS)) + 2
    fade_in, fade_out = 0.22, 0.40
    st_out = max(fade_in + 0.15, d - fade_out)

    if MOTION == "zoompan":
        zoom_in = index % 2 == 0
        z = ("min(1.02+0.00042*on,1.14)" if zoom_in else "max(1.14-0.00042*on,1.02)")
        bg = (f"[0:v]loop=loop={n}:size=1:start=0,fps={FPS},trim=duration={d:.3f},"
              f"setpts=PTS-STARTPTS,scale={W*2}:{H*2}:flags=lanczos,"
              f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
              f":d=1:s={W}x{H}:fps={FPS},setsar=1,format=yuv420p[bg]")
    elif MOTION == "scale":
        grow = "1+0.035*t/%.3f" % d
        bg = (f"[0:v]loop=loop={n}:size=1:start=0,fps={FPS},trim=duration={d:.3f},"
              f"setpts=PTS-STARTPTS,"
              f"scale=w='{W*2}*({grow})':h='{H*2}*({grow})':eval=frame:flags=bilinear,"
              f"crop={W}:{H}:'(iw-{W})/2':'(ih-{H})/2',setsar=1,format=yuv420p[bg]")
    else:
        bg = (f"[0:v]loop=loop={n}:size=1:start=0,fps={FPS},trim=duration={d:.3f},"
              f"setpts=PTS-STARTPTS,scale={W}:{H},setsar=1,format=yuv420p[bg]")

    fc = (
        bg + ";" +
        f"[1:v]loop=loop={n}:size=1:start=0,fps={FPS},trim=duration={d:.3f},"
        f"setpts=PTS-STARTPTS,scale={W}:{H}:flags=lanczos,format=yuva420p,"
        f"fade=t=in:st={fade_in}:d=0.55:alpha=1,"
        f"fade=t=out:st={st_out:.2f}:d={fade_out}:alpha=1[tx];"
        f"[bg][tx]overlay=x=0:y='14*(1-min(1,max(0,(t-{fade_in})/0.55)))'"
        f":format=yuv420[base];"
        f"[2:v]loop=loop={n}:size=1:start=0,fps={FPS},trim=duration={d:.3f},"
        f"setpts=PTS-STARTPTS,scale={W}:{H}:flags=lanczos,format=yuva420p,"
        f"fade=t=in:st=0:d=0.35:alpha=1[ov];"
        f"[base][ov]overlay=0:0:format=yuv420,format=yuv420p[v]"
    )
    _run(["ffmpeg", "-y", "-v", "error",
          "-framerate", str(FPS), "-i", layers["bg"],
          "-framerate", str(FPS), "-i", layers["text"],
          "-framerate", str(FPS), "-i", layers["overlay"],
          "-filter_complex", fc, "-map", "[v]", "-an", "-r", str(FPS),
          "-c:v", "libx264", "-preset", PRESET,
          "-crf", CRF,
          "-pix_fmt", "yuv420p", "-g", str(FPS * 2), str(out)], "clip")


def timeline(durations: list[float]) -> tuple[list[float], float]:
    """Start time of each scene on the final timeline, and the total duration."""
    starts, t = [], 0.0
    for i, d in enumerate(durations):
        starts.append(t)
        t += d - (TRANSITION if i < len(durations) - 1 else 0.0)
    return starts, t


def assemble_video(clips: list[Path], durations: list[float], out: Path) -> float:
    if len(clips) == 1:
        _run(["ffmpeg", "-y", "-v", "error", "-i", str(clips[0]), "-c", "copy", str(out)], "single")
        return durations[0]
    args = ["ffmpeg", "-y", "-v", "error"]
    for c in clips:
        args += ["-i", str(c)]
    parts, prev, acc = [], "[0:v]", 0.0
    for i in range(1, len(clips)):
        acc += durations[i - 1]
        offset = acc - TRANSITION * i
        label = f"[x{i}]" if i < len(clips) - 1 else "[v]"
        trans = TRANSITIONS[(i - 1) % len(TRANSITIONS)]
        parts.append(f"{prev}[{i}:v]xfade=transition={trans}:duration={TRANSITION}"
                     f":offset={offset:.3f}{label}")
        prev = label
    args += ["-filter_complex", ";".join(parts), "-map", "[v]", "-r", str(FPS),
             "-c:v", "libx264", "-preset", PRESET, "-crf", CRF,
             "-pix_fmt", "yuv420p", "-g", str(FPS * 2), str(out)]
    _run(args, "xfade")
    return timeline(durations)[1]


def assemble_audio(entries: list[tuple[Path, float]], total: float, out: Path) -> None:
    """Place each scene's voiceover at its timeline offset and mix to one track."""
    args = ["ffmpeg", "-y", "-v", "error"]
    for wav, _ in entries:
        args += ["-i", str(wav)]
    parts, labels = [], []
    for i, (_, start) in enumerate(entries):
        ms = max(0, int(round(start * 1000)))
        parts.append(f"[{i}:a]aformat=sample_fmts=fltp:sample_rates=44100:channel_layouts=stereo,"
                     f"adelay={ms}|{ms}[a{i}]")
        labels.append(f"[a{i}]")
    parts.append("".join(labels) +
                 f"amix=inputs={len(entries)}:normalize=0:dropout_transition=0,"
                 f"apad=whole_dur={total:.3f},atrim=0:{total:.3f},"
                 f"loudnorm=I=-16:TP=-1.5:LRA=11,aresample=44100[a]")
    args += ["-filter_complex", ";".join(parts), "-map", "[a]",
             "-c:a", "pcm_s16le", str(out)]
    _run(args, "audio")


def mux(video: Path, audio: Path, out: Path) -> None:
    _run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-i", str(audio),
          "-c:v", "copy", "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
          "-movflags", "+faststart", "-shortest", str(out)], "mux")


def probe(path: Path) -> dict:
    def q(*args):
        p = subprocess.run(["ffprobe", "-v", "error", *args, "-of", "default=nw=1:nk=1",
                            str(path)], capture_output=True, text=True)
        return p.stdout.strip()
    return {
        "duration": float(q("-show_entries", "format=duration") or 0),
        "size": int(float(q("-show_entries", "format=size") or 0)),
        "video_codec": q("-select_streams", "v:0", "-show_entries", "stream=codec_name"),
        "audio_codec": q("-select_streams", "a:0", "-show_entries", "stream=codec_name"),
        "width": q("-select_streams", "v:0", "-show_entries", "stream=width"),
        "height": q("-select_streams", "v:0", "-show_entries", "stream=height"),
    }

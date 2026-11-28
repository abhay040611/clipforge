"""EDL -> finished MP4 in one ffmpeg pass, then the engine's QC.

Reuses the engine's proven parts: frame-snapped segment selection with sample-accurate audio (no A/V drift),
grouped expressions for many cuts, measured-gain loudness mastering with a true-peak limiter, and qc.check.
Adds: face-tracked crop (per-frame x/y expressions), punch-in zooms (zoompan on output time), title + caption
overlay (one .ass), b-roll cut-ins with fades, voice enhancement, music with sidechain ducking.
"""
from __future__ import annotations

import re
from pathlib import Path

from app.editing import captions as capmod
from app.editing.styles import OUTPUT_SIZES
from app.pipeline.engine_adapter import engine_call
from engine import qc
from engine import render as erender
from engine.util import ffmpeg


def piecewise(keys: list[tuple[float, float]], var: str = "t") -> str:
    """Linear interpolation between (time, value) keys as an ffmpeg expression (held before/after)."""
    keys = sorted(keys)
    if len(keys) == 1:
        return f"{keys[0][1]:.3f}"
    terms = [f"lt({var},{keys[0][0]:.3f})*{keys[0][1]:.3f}"]
    for (t0, v0), (t1, v1) in zip(keys, keys[1:]):
        if t1 - t0 < 1e-3:
            continue
        slope = (v1 - v0) / (t1 - t0)
        terms.append(f"gte({var},{t0:.3f})*lt({var},{t1:.3f})*({v0:.3f}+{slope:.5f}*({var}-{t0:.3f}))")
    terms.append(f"gte({var},{keys[-1][0]:.3f})*{keys[-1][1]:.3f}")
    return erender.sum_expr(terms)


def _video_chain(edl: dict, src_w: int, src_h: int, W: int, H: int, fps: int, vexpr: str) -> list[str]:
    chain = [f"[0:v]fps={fps}", f"select='{vexpr}'", "setpts=N/FRAME_RATE/TB"]
    keys = edl.get("framing") or [{"t": 0, "mode": "blur"}]
    mode = keys[0].get("mode", "blur")
    if mode in ("track", "fixed") and keys[0].get("box"):
        b0 = keys[0]["box"]
        cw = int(round(b0["w"] * src_w / 2) * 2)
        ch = int(round(b0["h"] * src_h / 2) * 2)
        xs = [(k["t"], k["box"]["x"] * src_w) for k in keys if k.get("box")]
        ys = [(k["t"], k["box"]["y"] * src_h) for k in keys if k.get("box")]
        chain.append(f"crop={cw}:{ch}:x='clip({piecewise(xs)},0,iw-ow)':y='clip({piecewise(ys)},0,ih-oh)'")
        chain.append(f"scale={W}:{H}:flags=lanczos,setsar=1")
    else:
        chain.append(erender.reframe_filter("fit" if mode == "fit" else "blur", W, H))
    zooms = [e for e in edl.get("effects", []) if e["type"] in ("punch_in", "zoom")]
    if zooms:
        zk = [(0.0, 1.0)]
        for e in zooms:
            t, d, s = e["t"], e["d"], e["scale"]
            zk += [(t, 1.0), (t + 0.15, s), (t + max(0.3, d - 0.2), s), (t + d, 1.0)]
        z = piecewise(zk, "it")
        chain.append(f"zoompan=z='{z}':x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':d=1:s={W}x{H}:fps={fps}")
    return chain


def _audio_graph(edl: dict, expr: str, has_audio: bool, music_input: int | None, gain_db: float,
                 preset_like: dict, total: float) -> str:
    src = "[0:a]" if has_audio else "[1:a]"
    voice = [f"{src}asetnsamples=n=8:p=0", f"aselect='{expr}'", "asetpts=N/SR/TB", "asetnsamples=n=1024:p=0"]
    a = edl.get("audio", {})
    if a.get("enhance", True):
        voice += ["highpass=f=80", "lowpass=f=15000", "equalizer=f=3200:t=q:w=1.2:g=2"]
    if a.get("denoise", True):
        voice.append("afftdn=nr=10:nf=-45")
    master = erender.master_chain(preset_like, gain_db)
    if music_input is None:
        return ",".join(voice + master) + "[aout]"
    m = a["music"]
    return (",".join(voice) + ",asplit=2[vo][vsc];"
            f"[{music_input}:a]atrim=0:{total + 1:.2f},asetpts=PTS-STARTPTS,aresample=48000,"
            f"volume={m.get('gain_db', -18):.1f}dB[mus];"
            + ("[mus][vsc]sidechaincompress=threshold=0.008:ratio=20:attack=10:release=500[duck];"
               if m.get("duck", True) else "[mus]anull[duck];[vsc]anullsink;")
            + "[vo][duck]amix=inputs=2:duration=first:normalize=0," + ",".join(master) + "[aout]")


def render(edl: dict, src: Path, src_info: dict, work: Path, out: Path, assets: dict[str, Path] | None = None,
           runner=None) -> dict:
    """Render the EDL. `assets` maps asset ids (music, b-roll) to local files. Returns the QC report."""
    assets = assets or {}
    work.mkdir(parents=True, exist_ok=True)
    W, H = OUTPUT_SIZES[edl["aspect"]]
    fps = 30
    keeps = erender.snap([[s["src_in"], s["src_out"]] for s in edl["segments"]], fps)
    seek = round(max(0.0, keeps[0][0] - 1.0) * fps) / fps
    rk = [[a - seek, b - seek] for a, b in keeps]
    total = sum(b - a for a, b in rk)
    expr = erender.sum_expr([f"between(t,{a:.4f},{b - 0.0001:.4f})" for a, b in rk])
    half = 0.5 / fps
    vexpr = erender.sum_expr([f"between(t,{a - half:.5f},{b - half - 0.00001:.5f})" for a, b in rk])
    has_audio = bool(src_info.get("has_audio", True))
    lo = edl.get("audio", {})
    preset_like = {"loudness": {"target_lufs": lo.get("target_lufs", -14.0), "true_peak": lo.get("true_peak_db", -1.0),
                                "compress": True}}

    inputs = ["-ss", f"{seek:.6f}", "-i", str(src.resolve())]
    n_in = 1
    if not has_audio:
        inputs += ["-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo"]
        n_in += 1
    music_input = None
    music = (edl.get("audio") or {}).get("music")
    if music and music.get("asset_id") in assets:
        inputs += ["-stream_loop", "-1", "-i", str(assets[music["asset_id"]].resolve())]
        music_input, n_in = n_in, n_in + 1
    broll_inputs = []
    for b in edl.get("broll", []):
        if b["asset_id"] in assets:
            inputs += ["-i", str(assets[b["asset_id"]].resolve())]
            broll_inputs.append((n_in, b))
            n_in += 1

    vchain = _video_chain(edl, src_info["width"], src_info["height"], W, H, fps, vexpr)
    graph = [",".join(vchain) + "[base]"]
    last = "base"
    for i, (idx, b) in enumerate(broll_inputs):
        t0, d = b["t"], b["d"]
        graph.append(f"[{idx}:v]trim=0:{d:.3f},setpts=PTS-STARTPTS+{t0:.3f}/TB,fps={fps},"
                     f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},setsar=1,format=yuva420p,"
                     f"fade=in:st={t0:.3f}:d=0.25:alpha=1,fade=out:st={t0 + d - 0.25:.3f}:d=0.25:alpha=1[b{i}]")
        graph.append(f"[{last}][b{i}]overlay=eof_action=pass:enable='between(t,{t0:.3f},{t0 + d:.3f})'[v{i}]")
        last = f"v{i}"
    ass = work / "captions.ass"
    n_events = capmod.build_ass(edl, (W, H), ass)
    tail = f"[{last}]" + (f"subtitles={ass.name}," if n_events else "") + "format=yuv420p[vout]"
    graph.append(tail)

    def audio(gain):
        return _audio_graph(edl, expr, has_audio, music_input, gain, preset_like, total)

    with engine_call(runner):
        gain = 0.0
        if has_audio:  # measured gain (engine approach): audio-only passes until within 0.3 LU
            target = preset_like["loudness"]["target_lufs"]
            best = (99.0, 0.0)
            for _ in range(5):
                script = work / "loud.txt"
                script.write_text(audio(gain).replace("[aout]", ",ebur128=peak=true[m]"), encoding="utf-8")
                proc = ffmpeg([*inputs, "-vn", "-/filter_complex", script.name, "-map", "[m]", "-f", "null", "-"],
                              cwd=work)
                sm = proc.stderr[proc.stderr.rfind("Summary:"):]
                m = re.search(r"I:\s+(-?[\d.]+) LUFS", sm)
                lufs = float(m.group(1)) if m else -99.0
                if lufs < -70:
                    break
                best = min(best, (abs(target - lufs), gain))
                if abs(target - lufs) <= 0.3:
                    break
                gain += target - lufs
            gain = best[1]
        script = work / "filter.txt"
        script.write_text(";\n".join(graph) + ";\n" + audio(gain), encoding="utf-8")
        if runner is not None:
            runner.expected_s = total
        ffmpeg([*inputs, "-/filter_complex", script.name, "-map", "[vout]", "-map", "[aout]",
                "-c:v", "libx264", "-preset", "medium", "-crf", "20", "-c:a", "aac", "-aac_coder", "fast",
                "-b:a", "192k", "-ar", "48000", "-movflags", "+faststart", "-t", f"{total:.3f}", str(out.resolve())],
               cwd=work, timeout=max(900, total * 40))
        qc_preset = {"width": W, "height": H, "fps": fps, "loudness": preset_like["loudness"],
                     "max_duration": None, "captions": {"enabled": bool(n_events)},
                     "qc": {"max_black": 0.5, "max_freeze": 4.0, "max_silence": 1.5}}
        report = qc.check(out, qc_preset, ass if n_events else None)
        erender.thumbnail(out, report["measured"]["duration"], out.with_suffix(".jpg"))
    report["gain_db"] = gain
    report["caption_events"] = n_events
    return report

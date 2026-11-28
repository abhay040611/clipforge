"""Phase 6: automatic editing. Real ffmpeg renders, real transcription for caption sync, real face detection."""
import json
import re
import statistics
import subprocess
from pathlib import Path

import pytest

from app.editing import captions, edl_build, faces, render_edl, styles
from app.editing.translit import to_hinglish
from app.intelligence import presets
from app.pipeline import engine_adapter as ea
from app.schemas.edl import EDL
from engine.util import media_info
from tests.test_jobs import speech_video  # noqa: F401  (session fixture)

REAL = Path(__file__).resolve().parents[2] / "samples" / "audit" / "real" / "real_hindi.mp4"


@pytest.fixture(scope="session")
def speech(speech_video):  # noqa: F811
    from app.pipeline.transcribe_chunked import ChunkedTranscriber
    info = media_info(speech_video)
    tr = ChunkedTranscriber("auto", None, log=lambda m: None).run(speech_video, info["duration"])
    words = [w for s in tr["segments"] for w in s["words"]]
    sil = ea.detect_silences(speech_video, ea.load_preset())
    return speech_video, info, words, sil


def build(speech, preset="podcast_viral", aspect="9:16", **kw):
    src, info, words, sil = speech
    edl, notes = edl_build.build(words=words, silences=sil, start=0.5, end=min(info["duration"], 55), preset=preset,
                                 aspect=aspect, source={"asset_id": "a1", "fps": 30, "duration_s": info["duration"]},
                                 title=kw.pop("title", "Long pauses like the one you just heard are cut out"),
                                 **kw)
    return edl, notes


# ------------------------------------------------------------------ units
@pytest.mark.parametrize("src,want", [("यह सच है", "yah sach hai"), ("हमारे बारे में?", "hamare bare mein?"),
                                      ("काम", "kaam"), ("नहीं", "nahi"), ("already latin", "already latin")])
def test_hinglish_transliteration(src, want):
    assert to_hinglish(src) == want


def test_styles_cover_all_presets():
    assert set(styles.STYLES) == set(presets.PRESETS)
    for s in styles.STYLES.values():
        assert s["caption_template"] in captions.TEMPLATES and s["punch_scale"] <= 1.2  # restrained by design


def test_edl_build_valid_and_decisions(speech):
    edl, notes = build(speech)
    EDL.model_validate(edl)
    assert len(edl["segments"]) >= 2 and notes["removed_s"] > 1.5  # the 3 s pause is cut
    w = edl["captions"]["words"]
    assert w and all(a["t"] + a["d"] <= b["t"] + 1e-6 for a, b in zip(w, w[1:]))  # no overlaps
    assert edl["titles"] and edl["titles"][0]["t"] == 0
    ts = [e["t"] for e in edl["effects"]]
    assert all(b - a >= styles.get("podcast_viral")["punch_every_s"] - 0.2 for a, b in zip(ts, ts[1:]))
    assert edl["captions"]["position"]["y"] == styles.SAFE_CAPTION_Y["9:16"]


def test_unsupported_language_mode_is_refused(speech):
    with pytest.raises(ValueError, match="translation"):
        build(speech, language_mode="english")


def test_ass_templates_and_devanagari_font(tmp_path):
    edl = {"aspect": "9:16", "captions": {"template": "bold_pop", "words_per_card": 3, "words": [
        {"t": 0.0, "d": 0.4, "text": "यह", "emph": False}, {"t": 0.4, "d": 0.4, "text": "सच", "emph": True},
        {"t": 0.8, "d": 0.4, "text": "है।", "emph": False}]}, "titles": [{"t": 0, "d": 2, "text": "Title"}]}
    for tpl in captions.TEMPLATES:
        edl["captions"]["template"] = tpl
        n = captions.build_ass(edl, (1080, 1920), tmp_path / f"{tpl}.ass")
        text = (tmp_path / f"{tpl}.ass").read_text(encoding="utf-8")
        assert n >= 2 and captions.DEVANAGARI in text
        if tpl == "bold_pop":
            assert n == 4 and "\\fscx112" in text  # one event per word + title; active word pops
        if tpl == "karaoke":
            assert "\\kf" in text


# ------------------------------------------------------------------ renders (exit criterion: QC PASS across presets)
@pytest.mark.parametrize("preset", list(presets.PRESETS))
def test_every_preset_renders_and_passes_qc(speech, preset, tmp_path):
    src, info, _, _ = speech
    edl, _ = build(speech, preset=preset)
    rep = render_edl.render(edl, src, info, tmp_path / "w", tmp_path / "out.mp4")
    assert rep["passed"], [c for c in rep["checks"] if not c["ok"]]
    assert abs(rep["measured"]["lufs"] - styles.get(preset)["target_lufs"]) <= 1.0
    assert (rep["measured"]["width"], rep["measured"]["height"]) == (1080, 1920)


@pytest.mark.parametrize("aspect", ["1:1", "16:9", "4:5"])
def test_other_aspects(speech, aspect, tmp_path):
    src, info, _, _ = speech
    edl, _ = build(speech, aspect=aspect, caption_template="clean_subtitle")
    rep = render_edl.render(edl, src, info, tmp_path / "w", tmp_path / "out.mp4")
    assert rep["passed"] and (rep["measured"]["width"], rep["measured"]["height"]) == styles.OUTPUT_SIZES[aspect]


def test_caption_sync_median_under_50ms(speech, tmp_path):
    """Exit criterion: re-transcribe the rendered clip; caption word times vs when the words are spoken."""
    from app.pipeline.transcribe_chunked import ChunkedTranscriber
    src, info, _, _ = speech
    edl, _ = build(speech, preset="podcast_viral", title=None)
    out = tmp_path / "sync.mp4"
    assert render_edl.render(edl, src, info, tmp_path / "w", out)["passed"]
    heard = [w for s in ChunkedTranscriber("auto", "en", log=lambda m: None).run(out, media_info(out)["duration"])
             ["segments"] for w in s["words"]]
    norm = lambda s: re.sub(r"[^\w]", "", s.lower())  # noqa: E731
    shown = [(norm(w["text"]), w["t"]) for w in edl["captions"]["words"]]
    diffs, j = [], 0
    for text, t in shown:  # in-order match, each caption word to the next heard word with the same text
        for k in range(j, min(j + 6, len(heard))):
            if norm(heard[k]["word"]) == text and text:
                diffs.append(abs(heard[k]["start"] - t))
                j = k + 1
                break
    assert len(diffs) >= 0.8 * len(shown), (len(diffs), len(shown))
    med = statistics.median(diffs)
    print(f"CAPTION_SYNC matched={len(diffs)}/{len(shown)} median_ms={med * 1000:.0f} p95_ms={sorted(diffs)[int(0.95 * (len(diffs) - 1))] * 1000:.0f}")
    assert med <= 0.05, f"median caption offset {med * 1000:.0f} ms"


def _level(path: Path, a: float, b: float, band: str) -> float:
    proc = subprocess.run(["ffmpeg", "-v", "info", "-ss", str(a), "-t", str(b - a), "-i", str(path), "-af",
                           f"{band},astats=metadata=0:reset=0", "-f", "null", "-"], capture_output=True, text=True)
    m = re.findall(r"RMS level dB:\s*(-?[\d.]+|-inf)", proc.stderr)
    return float(m[-1]) if m and m[-1] != "-inf" else -120.0


def test_music_is_ducked_under_speech(speech, tmp_path):
    """Tap the renderer's real audio graph at the ducked-music point (before the mix). Measuring inside the final
    mix doesn't work: once the music is ducked, faint low-frequency voice leakage in the measurement band is louder
    than the music. Under speech the music must drop >= 8 dB versus the pause."""
    from engine import render as er
    src, info, _, _ = speech
    music = tmp_path / "music.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=35:duration=40", "-ac", "2",
                    str(music)], check=True)
    keeps = [[1.0, 15.0]]  # source 20-34 s after the 19 s seek: narration, then the 3 s pause
    expr = er.sum_expr([f"between(t,{a:.4f},{b - 0.0001:.4f})" for a, b in keeps])
    edl = {"audio": {"enhance": True, "denoise": True, "music": {"asset_id": "m1", "gain_db": -16, "duck": True}}}
    preset_like = {"loudness": {"target_lufs": -14, "true_peak": -1, "compress": True}}
    graph = render_edl._audio_graph(edl, expr, True, 1, 0.0, preset_like, 14.0)
    assert "sidechaincompress" in graph
    tap = graph.split("[vo][duck]amix")[0] + "[vo]anullsink;[duck]anull[aout]"
    (tmp_path / "g.txt").write_text(tap, encoding="utf-8")
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", "19", "-i", str(src), "-stream_loop", "-1", "-i", str(music),
                    "-/filter_complex", "g.txt", "-map", "[aout]", "-t", "14", "tap.wav"], cwd=tmp_path, check=True)
    speech_lvl = _level(tmp_path / "tap.wav", 2.0, 6.0, "anull")
    pause_lvl = _level(tmp_path / "tap.wav", 8.6, 10.0, "anull")
    assert pause_lvl - speech_lvl >= 8.0, (speech_lvl, pause_lvl)


def test_music_render_passes_qc(speech, tmp_path):
    src, info, _, _ = speech
    music = tmp_path / "music.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=90", "-ac", "2",
                    str(music)], check=True)
    edl, _ = build(speech, preset="motivational", music={"asset_id": "m1", "license": "user_upload", "duck": True})
    rep = render_edl.render(edl, src, info, tmp_path / "w", tmp_path / "out.mp4", {"m1": music})
    assert rep["passed"], [c for c in rep["checks"] if not c["ok"]]


def test_broll_cut_in_appears(speech, tmp_path):
    src, info, _, _ = speech
    clipf = tmp_path / "b.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=640x360:d=5:r=30",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", str(clipf)], check=True)
    edl, _ = build(speech, broll=[{"t": 4.0, "d": 2.0, "asset_id": "b1", "license": "user_upload"}],
                   caption_template="minimal", title=None)
    edl["effects"] = []
    out = tmp_path / "b_out.mp4"
    assert render_edl.render(edl, src, info, tmp_path / "w", out, {"b1": clipf})["passed"]

    def mean_rgb(t):
        raw = subprocess.run(["ffmpeg", "-v", "error", "-ss", str(t), "-i", str(out), "-frames:v", "1", "-vf",
                              "scale=8:8", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
        return [sum(raw[i::3]) / 64 for i in range(3)]
    r, g, b = mean_rgb(5.0)
    assert r > 150 and g < 90 and b < 90          # red cut-in on screen
    r2, g2, b2 = mean_rgb(8.0)
    assert not (r2 > 150 and g2 < 90 and b2 < 90)  # and gone afterwards


@pytest.mark.skipif(not REAL.exists(), reason="real camera sample not present on this machine")
def test_face_tracking_keeps_face_in_frame(tmp_path):
    """Exit criterion: >= 95% of samples where the source shows a face, the 9:16 output does too."""
    from benchmarks.framing_bench import measure
    moving = tmp_path / "moving.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-t", "8", "-i", str(REAL), "-f", "lavfi", "-i",
                    "color=c=0x303030:s=1920x1080:r=30:d=8", "-filter_complex",
                    "[0:v]scale=540:960[p];[1:v][p]overlay=x='690+600*sin(2*PI*t/8)':y=60:shortest=1[v]",
                    "-map", "[v]", "-map", "0:a", "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-t", "8",
                    str(moving)], check=True)
    r = measure(moving, tmp_path)
    assert r["tracked"]["face_in_frame"] >= 0.95 and r["tracked"]["qc_passed"], r
    assert r["centre_crop"]["face_in_frame"] < r["tracked"]["face_in_frame"]


def test_no_faces_falls_back_to_blur():
    fr = faces.framing([[] for _ in range(20)], 1920, 1080, "9:16")
    assert fr["keys"][0]["mode"] == "blur" and "fallback" in fr["stats"]


def test_piecewise_expression_evaluates():
    expr = render_edl.piecewise([(0.0, 10.0), (2.0, 30.0), (4.0, 30.0)])
    env = {"lt": lambda a, b: float(a < b), "gte": lambda a, b: float(a >= b)}
    for t, want in ((-1, 10), (1.0, 20), (3.0, 30), (9, 30)):
        code = re.sub(r"\bt\b", f"({t})", expr)
        assert abs(eval(code, env) - want) < 1e-6  # noqa: S307 - test-only, our own expression

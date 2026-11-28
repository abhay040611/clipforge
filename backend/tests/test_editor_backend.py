"""Phase 8 backend: an edited EDL renders exactly as specified (duration + caption text), segment rules, pickers."""
import copy
import re
import subprocess

import pytest
from pydantic import ValidationError

from app.editing import captions, render_edl
from app.schemas.edl import EDL
from engine.util import media_info
from tests.helpers import csrf, user_client
from tests.test_editing import build, speech  # noqa: F401  (fixtures)
from tests.test_jobs import speech_video  # noqa: F401  (fixture used by `speech`)


def _user_edits(edl: dict) -> dict:
    """What a user does in the editor: split a segment, trim one, rewrite a word, add a title."""
    e = copy.deepcopy(edl)
    k = max(range(len(e["segments"])), key=lambda i: e["segments"][i]["src_out"] - e["segments"][i]["src_in"])
    s0 = e["segments"][k]
    mid = round((s0["src_in"] + s0["src_out"]) / 2, 3)
    e["segments"] = [*e["segments"][:k], {"src_in": s0["src_in"], "src_out": mid - 0.5},
                     {"src_in": mid, "src_out": s0["src_out"]}, *e["segments"][k + 1:]]
    e["segments"][-1]["src_out"] = round(e["segments"][-1]["src_out"] - 1.0, 3)
    total = sum(s["src_out"] - s["src_in"] for s in e["segments"])
    words = [w for w in e["captions"]["words"] if w["t"] + w["d"] <= total - 0.05]
    words[2]["text"] = "ZEBRA"
    e["captions"]["words"] = words
    e["titles"] = [{"t": 0.0, "d": 1.5, "text": "Edited by hand", "style": "card"}]
    e["effects"] = [x for x in e["effects"] if x["t"] + x["d"] <= total]
    return EDL.model_validate(e).model_dump(mode="json", exclude_none=True)


def test_edited_edl_renders_exactly(speech, tmp_path):  # noqa: F811
    src, info, _, _ = speech
    edl, _ = build(speech)
    e = _user_edits(edl)
    out = tmp_path / "edited.mp4"
    rep = render_edl.render(e, src, info, tmp_path / "w", out)
    assert rep["passed"], [c for c in rep["checks"] if not c["ok"]]
    want = sum(s["src_out"] - s["src_in"] for s in e["segments"])
    assert abs(media_info(out)["duration"] - want) <= 1 / 30 + 0.025, (media_info(out)["duration"], want)
    srt = tmp_path / "e.srt"
    assert captions.build_srt(e, srt) > 0
    srt_words = " ".join(l for l in srt.read_text(encoding="utf-8").splitlines()
                         if l and not l.isdigit() and "-->" not in l).split()
    assert srt_words == [w["text"] for w in e["captions"]["words"]]
    assert "ZEBRA" in srt_words
    ass = (tmp_path / "w" / "captions.ass").read_text(encoding="utf-8")
    assert "ZEBRA" in ass and "Edited by hand" in ass  # the burned-in captions use the edited words too
    times = re.findall(r"(\d\d:\d\d:\d\d,\d{3}) --> (\d\d:\d\d:\d\d,\d{3})", srt.read_text(encoding="utf-8"))
    assert times and times[-1][1] <= "00:00:%02d,999" % int(want)


@pytest.mark.parametrize("segs,msg", [
    ([{"src_in": 10, "src_out": 20}, {"src_in": 5, "src_out": 8}], "source order"),
    ([{"src_in": 10, "src_out": 20}, {"src_in": 19, "src_out": 25}], "overlaps"),
])
def test_segments_must_be_ordered(speech, segs, msg):  # noqa: F811
    edl, _ = build(speech)
    bad = {**edl, "segments": segs, "captions": {**edl["captions"], "words": []}, "effects": [], "titles": []}
    with pytest.raises(ValidationError, match="source order"):
        EDL.model_validate(bad)


@pytest.mark.usefixtures("api")
def test_asset_picker_lists_only_own_assets_of_kind(tmp_path):
    from tests.test_clips_api import _upload
    c, other = user_client("pick@example.com"), user_client("pock@example.com")
    wav = tmp_path / "bed.wav"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=220:duration=4", str(wav)], check=True)
    r, aid = _upload(c, wav, "music")
    assert r.status_code == 200
    assert [a["id"] for a in c.get("/api/v1/assets?kind=music").json()] == [aid]
    assert c.get("/api/v1/assets?kind=broll").json() == []
    assert other.get("/api/v1/assets?kind=music").json() == []
    assert c.get("/api/v1/assets?kind=nope").status_code == 422


def test_saving_an_edit_keeps_caption_size(speech, tmp_path):  # noqa: F811
    """Regression: a saved (validated) EDL used to gain font_size=72, shrinking captions vs the AI version."""
    edl, _ = build(speech)
    saved = EDL.model_validate(edl).model_dump(mode="json", exclude_none=True)
    assert "font_size" not in saved["captions"]
    a, b = tmp_path / "a.ass", tmp_path / "b.ass"
    captions.build_ass(edl, (1080, 1920), a)
    captions.build_ass(saved, (1080, 1920), b)
    style = lambda p: next(l for l in p.read_text(encoding="utf-8").splitlines() if l.startswith("Style: Cap"))  # noqa: E731
    assert style(a) == style(b)

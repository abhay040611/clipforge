import copy
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.schemas.edl import EDL, json_schema

SAMPLE = {
    "aspect": "9:16", "preset": "podcast_viral",
    "source": {"asset_id": "a1", "fps": 30, "duration_s": 3600},
    "segments": [{"src_in": 312.4, "src_out": 318.9}, {"src_in": 320.0, "src_out": 341.5}],
    "captions": {"template": "bold_pop", "language_mode": "hinglish_latin",
                 "words": [{"t": 0.0, "d": 0.3, "text": "Yeh"}, {"t": 0.3, "d": 0.4, "text": "sach", "emph": True}]},
    "framing": [{"t": 0, "mode": "track", "subject": "speaker_1", "box": {"x": 0.3, "y": 0.1, "w": 0.4, "h": 0.8}}],
    "broll": [{"t": 4.0, "d": 2.5, "asset_id": "b1", "license": "user_upload"},
              {"t": 10.0, "d": 2.0, "asset_id": "b2", "license": "stock", "license_ref": "provider:123"}],
    "audio": {"music": {"asset_id": "m1", "license": "stock", "gain_db": -20}},
    "titles": [{"t": 0, "d": 2, "text": "The client isn't always right"}],
    "effects": [{"t": 9.1, "type": "punch_in", "scale": 1.12}],
}


def bad(**patch):
    d = copy.deepcopy(SAMPLE)
    for k, v in patch.items():
        d[k] = v
    return d


def test_sample_valid_and_duration():
    e = EDL.model_validate(SAMPLE)
    assert e.output_duration == pytest.approx(6.5 + 21.5)


def test_roundtrip_json():
    e = EDL.model_validate(SAMPLE)
    assert EDL.model_validate_json(e.model_dump_json()) == e


@pytest.mark.parametrize("doc,msg", [
    (bad(segments=[]), "at least 1"),
    (bad(segments=[{"src_in": 10, "src_out": 10}]), "40 ms"),
    (bad(segments=[{"src_in": 3590, "src_out": 3700}]), "after the source"),
    (bad(titles=[{"t": 27, "d": 5, "text": "x"}]), "past the output end"),
    (bad(broll=[{"t": 4, "d": 3, "asset_id": "b", "license": "stock"},
                {"t": 5, "d": 1, "asset_id": "c", "license": "stock"}]), "overlap"),
    (bad(broll=[{"t": 4, "d": 1, "asset_id": "b", "license": "pirated"}]), "license"),
    (bad(aspect="21:9"), "aspect"),
    (bad(unknown_field=1), "Extra inputs"),
    (bad(captions={"words": [{"t": 1, "d": 0.2, "text": "b"}, {"t": 0.5, "d": 0.2, "text": "a"}]}), "sorted"),
])
def test_rejects_invalid(doc, msg):
    with pytest.raises(ValidationError, match=msg):
        EDL.model_validate(doc)


def test_json_schema_is_exported_and_current():
    path = Path(__file__).resolve().parents[1] / "schemas" / "edl.schema.json"
    assert json.loads(path.read_text(encoding="utf-8")) == json_schema(), \
        "regenerate: python -m app.schemas.export"

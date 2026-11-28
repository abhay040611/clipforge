"""Edit Decision List (EDL): the single contract between AI editing, the manual editor and the renderer.

Times: `src_in`/`src_out` are SOURCE seconds; every other `t` is OUTPUT-timeline seconds (after trims).
Validation here is structural + semantic (ordering, overlaps, bounds against the output duration).
"""
from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

EDL_VERSION = 1
NonNeg = Annotated[float, Field(ge=0)]
Pos = Annotated[float, Field(gt=0)]
Unit = Annotated[float, Field(ge=0, le=1)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Source(Strict):
    asset_id: str = Field(min_length=1)
    fps: Pos
    duration_s: Pos


class Segment(Strict):
    src_in: NonNeg
    src_out: NonNeg

    @model_validator(mode="after")
    def _order(self):
        if self.src_out - self.src_in < 0.04:
            raise ValueError("segment must be at least 40 ms (src_out > src_in)")
        return self


class Word(Strict):
    t: NonNeg
    d: Pos
    text: str = Field(min_length=1, max_length=64)
    emph: bool = False
    speaker: str | None = None


class Position(Strict):
    x: Unit = 0.5
    y: Unit = 0.72  # fraction of frame height; safe zone enforced by the renderer


class Captions(Strict):
    enabled: bool = True
    template: str = Field(default="bold_pop", max_length=40)
    font: str | None = Field(default=None, max_length=80)
    font_size: Annotated[int, Field(ge=12, le=200)] | None = None  # None = the template's size
    position: Position = Position()
    language_mode: Literal["source", "english", "hindi_devanagari", "hinglish_latin"] = "source"
    words_per_card: Annotated[int, Field(ge=1, le=12)] = 3
    words: list[Word] = Field(default_factory=list, max_length=20000)


class Box(Strict):
    x: Unit
    y: Unit
    w: Annotated[float, Field(gt=0, le=1)]
    h: Annotated[float, Field(gt=0, le=1)]


class FramingKey(Strict):
    t: NonNeg
    mode: Literal["track", "fixed", "fit", "blur", "split"]
    subject: str | None = None
    box: Box | None = None


class BRoll(Strict):
    t: NonNeg
    d: Pos
    asset_id: str
    license: Literal["user_upload", "stock", "generated"]
    license_ref: str | None = None
    transition: Literal["cut", "crossfade", "slide", "zoom"] = "crossfade"
    layout: Literal["full", "pip", "split"] = "full"


class Music(Strict):
    asset_id: str
    license: Literal["user_upload", "stock", "generated"]
    gain_db: Annotated[float, Field(ge=-60, le=0)] = -18
    duck: bool = True


class Audio(Strict):
    enhance: bool = True
    denoise: bool = True
    target_lufs: Annotated[float, Field(ge=-30, le=-8)] = -14
    true_peak_db: Annotated[float, Field(ge=-6, le=0)] = -1.0
    music: Music | None = None


class Title(Strict):
    t: NonNeg
    d: Pos
    text: str = Field(min_length=1, max_length=200)
    style: str = "card"


class Effect(Strict):
    t: NonNeg
    d: Pos = 0.5
    type: Literal["punch_in", "zoom", "shake", "highlight", "flash"]
    scale: Annotated[float, Field(ge=1, le=2)] = 1.1


class EDL(Strict):
    edl_version: Literal[1] = EDL_VERSION
    aspect: Literal["9:16", "1:1", "16:9", "4:5"]
    preset: str = Field(min_length=1, max_length=40)
    source: Source
    segments: list[Segment] = Field(min_length=1, max_length=2000)
    captions: Captions = Captions()
    framing: list[FramingKey] = Field(default_factory=list, max_length=20000)
    broll: list[BRoll] = Field(default_factory=list, max_length=100)
    audio: Audio = Audio()
    titles: list[Title] = Field(default_factory=list, max_length=50)
    effects: list[Effect] = Field(default_factory=list, max_length=500)

    @property
    def output_duration(self) -> float:
        return sum(s.src_out - s.src_in for s in self.segments)

    @model_validator(mode="after")
    def _semantics(self):
        src_end = self.source.duration_s + 1e-3
        for i, s in enumerate(self.segments):
            if s.src_out > src_end:
                raise ValueError(f"segments[{i}] ends after the source ({s.src_out} > {self.source.duration_s})")
            if i and s.src_in < self.segments[i - 1].src_out - 1e-3:
                raise ValueError(f"segments[{i}] overlaps or comes before segments[{i - 1}]: keep segments in "
                                 f"source order without overlaps")
        dur = self.output_duration + 1e-3

        def inside(name: str, items, need_d: bool = True):
            for i, it in enumerate(items):
                end = it.t + (it.d if need_d else 0)
                if end > dur:
                    raise ValueError(f"{name}[{i}] runs past the output end ({end:.2f}s > {dur:.2f}s)")

        inside("captions.words", self.captions.words)
        inside("broll", self.broll)
        inside("titles", self.titles)
        inside("effects", self.effects)
        inside("framing", self.framing, need_d=False)

        def ordered(name: str, items):
            ts = [it.t for it in items]
            if ts != sorted(ts):
                raise ValueError(f"{name} must be sorted by t")

        ordered("captions.words", self.captions.words)
        ordered("framing", self.framing)
        ordered("broll", self.broll)
        for a, b in zip(self.broll, self.broll[1:]):
            if a.t + a.d > b.t + 1e-6:
                raise ValueError("broll items overlap")
        return self


def json_schema() -> dict:
    return EDL.model_json_schema()

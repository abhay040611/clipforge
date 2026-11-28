// Run: node --test src/lib/edl.test.ts   (Node 24 runs TypeScript directly)
import assert from "node:assert/strict";
import { test } from "node:test";
import {
  boxAt, cardAt, cropSize, deleteSegment, duration, History, outToSrc, retimeWords, segmentAt, setAspect,
  splitAt, srcToOut, trimSegment, zoomAt, type EDL,
} from "./edl.ts";

function edl(): EDL {
  return {
    aspect: "9:16", preset: "podcast_viral",
    source: { asset_id: "a", fps: 30, duration_s: 60 },
    segments: [{ src_in: 10, src_out: 20 }, { src_in: 30, src_out: 40 }],
    captions: { enabled: true, template: "bold_pop", position: { x: 0.5, y: 0.7 }, language_mode: "source", words_per_card: 3,
      words: [
        { t: 1, d: 0.4, text: "one" }, { t: 5, d: 0.4, text: "two." }, { t: 9, d: 0.4, text: "three" },
        { t: 12, d: 0.4, text: "four" }, { t: 18, d: 0.4, text: "five" },
      ] },
    framing: [{ t: 0, mode: "track", box: { x: 0.2, y: 0, w: 0.316, h: 1 } }, { t: 10, mode: "track", box: { x: 0.6, y: 0, w: 0.316, h: 1 } }],
    broll: [], audio: { enhance: true, denoise: true, target_lufs: -14, true_peak_db: -1 },
    titles: [{ t: 0, d: 2, text: "Title" }],
    effects: [{ t: 17, d: 1.2, type: "punch_in", scale: 1.1 }],
  };
}

test("time mapping both ways", () => {
  const s = edl().segments;
  assert.equal(duration(s), 20);
  assert.equal(outToSrc(5, s), 15);
  assert.equal(outToSrc(12, s), 32);
  assert.equal(srcToOut(32, s), 12);
  assert.equal(srcToOut(25, s), null); // cut
  assert.equal(segmentAt(9.9, s), 0);
  assert.equal(segmentAt(10.5, s), 1);
});

test("trimming re-times captions onto the same spoken words", () => {
  const e = trimSegment(edl(), 0, { src_in: 14 }); // cut the first 4 s
  assert.equal(duration(e.segments), 16);
  const texts = e.captions.words.map((w) => w.text);
  assert.deepEqual(texts, ["two.", "three", "four", "five"]); // "one" (source 11 s) was cut
  assert.equal(e.captions.words[0].t, 1); // "two." was at source 15 s -> now 1 s into the clip
  assert.equal(e.captions.words.find((w) => w.text === "four")!.t, 8); // source 32 s
});

test("trim bounds: source, neighbours, minimum length", () => {
  const e = edl();
  assert.equal(trimSegment(e, 0, { src_in: -5 }).segments[0].src_in, 0);
  assert.equal(trimSegment(e, 0, { src_out: 35 }).segments[0].src_out, 30); // can't run into the next segment
  assert.equal(trimSegment(e, 1, { src_out: 99 }).segments[1].src_out, 60);
  const tiny = trimSegment(e, 1, { src_in: 39.99 });
  assert.ok(tiny.segments[1].src_out - tiny.segments[1].src_in >= 0.1 - 1e-9);
});

test("split and delete", () => {
  const e = splitAt(edl(), 5);
  assert.deepEqual(e.segments, [{ src_in: 10, src_out: 15 }, { src_in: 15, src_out: 20 }, { src_in: 30, src_out: 40 }]);
  assert.equal(duration(e.segments), 20); // a split alone changes nothing on screen
  const base = edl();
  assert.equal(splitAt(base, 0.01), base); // too close to an edge: unchanged (same object)
  const d = deleteSegment(e, 1);
  assert.equal(duration(d.segments), 15);
  assert.deepEqual(d.captions.words.map((w) => w.text), ["one", "four", "five"]); // "two." (15 s) and "three" (19 s) were in the deleted part
  assert.ok(d.effects.every((x) => x.t + x.d <= 15)); // the punch-in at 17 s was dropped/clamped
  assert.equal(deleteSegment({ ...edl(), segments: [{ src_in: 0, src_out: 5 }] }, 0).segments.length, 1);
});

test("aspect change keeps tracked centres", () => {
  const e = setAspect(edl(), "1:1", 1920, 1080);
  const { w } = cropSize(1920, 1080, "1:1");
  assert.ok(Math.abs(e.framing[0].box!.w - w) < 1e-3);
  const c0 = 0.2 + 0.316 / 2;
  assert.ok(Math.abs(e.framing[0].box!.x + e.framing[0].box!.w / 2 - c0) < 2e-3);
  assert.equal(e.aspect, "1:1");
});

test("preview helpers: framing interpolation, zoom, caption cards", () => {
  const e = edl();
  assert.ok(Math.abs(boxAt(e, 5)!.x - 0.4) < 1e-9);
  assert.equal(zoomAt(e, 10), 1);
  assert.ok(zoomAt(e, 17.6) > 1.09);
  const card = cardAt(e.captions.words, 3, 5.1)!;
  assert.deepEqual(card.words.map((w) => w.text), ["two."]); // a pause > 0.6 s starts a new card (matches the renderer)
  assert.equal(card.active, 0);
  const dense = [{ t: 0, d: 0.3, text: "a" }, { t: 0.35, d: 0.3, text: "b" }, { t: 0.7, d: 0.3, text: "c" }, { t: 1.05, d: 0.3, text: "d" }];
  assert.deepEqual(cardAt(dense, 3, 0.5)!.words.map((w) => w.text), ["a", "b", "c"]);
  assert.equal(cardAt(dense, 3, 0.5)!.active, 1);
  assert.equal(cardAt(dense, 3, 5), null);
});

test("a trim through a word never leaves a caption past the end", () => {
  const e = edl();
  e.captions.words.push({ t: 19.5, d: 0.45, text: "end" }); // spoken at source 39.5-39.95
  const t = trimSegment(e, 1, { src_out: 39.8 }); // after its midpoint (39.725), before it ends (39.95)
  const total = duration(t.segments);
  assert.ok(t.captions.words.every((w) => w.t + w.d <= total + 1e-9), JSON.stringify(t.captions.words.slice(-1)));
  assert.equal(t.captions.words.at(-1)!.text, "end");
});

test("retiming is stable for an unchanged timeline", () => {
  const e = edl();
  assert.deepEqual(retimeWords(e.captions.words, e.segments, e.segments).map((w) => w.t), e.captions.words.map((w) => w.t));
});

test("undo / redo", () => {
  const h = new History(edl());
  const a = h.push(splitAt(h.present, 5));
  const b = h.push(deleteSegment(a, 0));
  assert.equal(h.present, b);
  assert.equal(h.undo(), a);
  assert.equal(h.undo().segments.length, 2);
  assert.equal(h.canUndo, false);
  assert.equal(h.redo(), a);
  h.push(trimSegment(a, 0, { src_in: 11 }));
  assert.equal(h.canRedo, false); // a new edit clears the redo stack
});

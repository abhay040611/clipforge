import { expect, test } from "@playwright/test";
import path from "node:path";
import { call, E2E, userWithClip } from "./helpers";

// Phase 8 exit test: manual edits in the browser editor -> saved version -> export that matches the EDL exactly
// (duration and caption text).
type EDL = { segments: { src_in: number; src_out: number }[]; captions: { template: string; words: { text: string }[] };
  titles: { text: string }[] };

const lengthOf = async (page: import("@playwright/test").Page) =>
  parseFloat((await page.getByTestId("clip-length").innerText()).replace(" s", ""));

test("edit a clip by hand and export exactly what the EDL says", async ({ page }) => {
  const clipId = await userWithClip(page, `editor-${Date.now()}@example.com`);
  await page.goto(`/clips/${clipId}`);
  await page.getByTestId("open-editor").click();
  await expect(page.getByTestId("editor")).toBeVisible();
  await expect(page.getByText("Version 1", { exact: true })).toBeVisible();
  // the preview streams the small editor proxy (made in the background after analysis), not the original upload
  await expect(page.locator("video").first()).toHaveAttribute("src", /\/proxy\//);
  const original = await lengthOf(page);

  // preview plays through the cut list
  await page.getByTestId("play").click();
  await page.waitForTimeout(1500);
  await page.getByTestId("play").click();
  const played = parseFloat((await page.getByTestId("time").innerText()).split("/")[0]);
  expect(played).toBeGreaterThan(0.5);

  // split the first segment at its middle, then delete the second half
  const seg0 = page.getByTestId("segment-0");
  const box = (await seg0.boundingBox())!;
  await page.getByTestId("timeline").click({ position: { x: box.x - (await page.getByTestId("timeline").boundingBox())!.x + box.width / 2, y: 20 } });
  const before = await page.locator('[data-testid^="segment-"]').count();
  await page.getByTestId("split").click();
  await expect(page.locator('[data-testid^="segment-"]')).toHaveCount(before + 1);
  expect(await lengthOf(page)).toBeCloseTo(original, 1); // a split alone changes nothing
  await page.getByTestId("segment-1").click({ position: { x: 12, y: 30 } });
  await page.getByTestId("delete-segment").click();
  const afterDelete = await lengthOf(page);
  expect(afterDelete).toBeLessThan(original - 0.3);

  // undo / redo
  await page.getByTestId("undo").click();
  expect(await lengthOf(page)).toBeCloseTo(original, 1);
  await page.getByTestId("redo").click();
  expect(await lengthOf(page)).toBeCloseTo(afterDelete, 2);

  // drag the end of the last segment to trim it (one undo step)
  const segs = page.locator('[data-testid^="segment-"]');
  const last = (await segs.count()) - 1;
  const handle = page.getByTestId(`trim-out-${last}`);
  await page.getByTestId(`segment-${last}`).hover();
  const hb = (await handle.boundingBox())!;
  await page.mouse.move(hb.x + hb.width / 2, hb.y + hb.height / 2);
  await page.mouse.down();
  await page.mouse.move(hb.x - 30, hb.y + hb.height / 2, { steps: 6 });
  await page.mouse.up();
  const trimmed = await lengthOf(page);
  expect(trimmed).toBeLessThan(afterDelete - 0.2);

  // captions: style + rewrite a word; text: add a title
  await page.getByRole("tab", { name: "Captions" }).click();
  await page.getByLabel("Caption style").selectOption("boxed");
  const firstWord = page.getByLabel("Caption word 1", { exact: true });
  await firstWord.fill("ZEBRA");
  await page.getByRole("tab", { name: "Text" }).click();
  await page.getByTestId("add-title").click();
  await page.getByLabel("Title 1 text", { exact: true }).fill("Hand edit");
  await expect(page.getByText("Unsaved changes")).toBeVisible();
  await page.getByRole("tab", { name: "Captions" }).click();
  await page.screenshot({ path: path.join(E2E, "shots", "6-editor.png"), fullPage: true });

  // save -> version 2, then export it
  await page.getByTestId("save").click();
  await expect(page.getByText("Saved as version 2.")).toBeVisible();
  await page.getByTestId("export").click();
  await expect(page.getByTestId("export-done")).toBeVisible({ timeout: 4 * 60_000 });

  // the export equals the saved EDL
  const v2 = await call<{ edl: EDL }>(page, "GET", `/clips/${clipId}/versions/2`);
  const want = v2.edl.segments.reduce((a, s) => a + s.src_out - s.src_in, 0);
  expect(want).toBeCloseTo(trimmed, 1);
  expect(v2.edl.captions.template).toBe("boxed");
  expect(v2.edl.captions.words[0].text).toBe("ZEBRA");
  expect(v2.edl.titles.map((x) => x.text)).toContain("Hand edit");
  const clip = await call<{ current_version: number; exports: { id: string; version: number }[] }>(page, "GET", `/clips/${clipId}`);
  expect(clip.current_version).toBe(2);
  const ex = clip.exports.find((e) => e.version === 2)!;
  const detail = await call<{ qc: { passed: boolean; measured: { duration: number } }; srt_url: string }>(page, "GET", `/exports/${ex.id}`);
  expect(detail.qc.passed).toBe(true);
  expect(Math.abs(detail.qc.measured.duration - want)).toBeLessThan(0.1);
  const srt = await (await page.request.get(detail.srt_url)).text();
  const srtWords = srt.split(/\r?\n/).filter((l) => l && !/^\d+$/.test(l) && !l.includes("-->")).join(" ").split(/\s+/);
  expect(srtWords).toEqual(v2.edl.captions.words.map((w) => w.text));

  // clip page shows the new version
  await page.getByTestId("export-done").click();
  await expect(page.getByText("Your edit").first()).toBeVisible();
});

test("the editor refuses to overwrite a newer version", async ({ page, browser }) => {
  const clipId = await userWithClip(page, `conflict-${Date.now()}@example.com`);
  await page.goto(`/clips/${clipId}/edit`);
  await expect(page.getByTestId("editor")).toBeVisible();
  // the same account saves from another tab first
  const other = await browser.newContext({ storageState: await page.context().storageState() });
  const tab2 = await other.newPage();
  await tab2.goto(`/clips/${clipId}/edit`);
  await tab2.getByRole("tab", { name: "Text" }).click();
  await tab2.getByTestId("add-title").click();
  await tab2.getByTestId("save").click();
  await expect(tab2.getByText("Saved as version 2.")).toBeVisible();
  // this tab's save must be refused, not silently overwrite
  await page.getByRole("tab", { name: "Text" }).click();
  await page.getByTestId("add-title").click();
  await page.getByTestId("save").click();
  await expect(page.getByText(/changed since you opened it/)).toBeVisible();
  await other.close();
});

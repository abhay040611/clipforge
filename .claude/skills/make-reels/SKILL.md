---
name: make-reels
description: Turn a long video or podcast into vertical Shorts/Reels/TikToks by choosing the best moments from the transcript. Use when the user asks for shorts, reels, clips, or highlights.
---

# Make Reels from a long video

You pick the moments — that is what makes clips go viral. The engine does the cutting.

1. **Transcribe**:
   ```
   python -m engine transcribe "<video>"
   ```
   Then read `work/engine/<name>/transcript.txt` (lines look like `[MM:SS.ss - MM:SS.ss] text`).

2. **Choose N clips** (default 3–5). A good clip:
   - **Hook in the first 3 seconds** — starts on a bold claim, question, number, or conflict. Never on "so", "and", "basically".
   - **One complete idea** with a payoff at the end. Ends on a full sentence.
   - **20–55 seconds** of speech (cuts will shorten it ~10–25%). Hard limit: shorts 60s, tiktok/instagram 90s.
   - No references to things outside the clip ("like I said earlier").
   - Gaming: big plays, fails, funny reactions — look for loud reactions in the transcript.

3. **Write `work/engine/<name>/clips.json`** (times in seconds, from the transcript):
   ```json
   [
     {"start": 312.4, "end": 356.0, "title": "paisa_kaise_banaye"},
     {"start": 1288.1, "end": 1331.5, "title": "sabse_badi_galti"}
   ]
   ```
   Titles become file names: short, lowercase, underscores.

4. **Render**:
   ```
   python -m engine clips "<video>" --clips-file work/engine/<name>/clips.json --platform shorts
   ```
   Fully automatic fallback (no judgement, energy-based): `python -m engine clips "<video>" --count 5 --auto`

5. **QC** runs on every clip. Fix FAILs with the `quality-check` skill.

6. **Report** a table: clip file, duration, the hook line, and a suggested caption/title for posting.

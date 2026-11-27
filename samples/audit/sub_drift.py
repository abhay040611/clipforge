"""Signed caption-vs-speech offsets per quarter of the video: a growing value means drift."""
import json
import re
import statistics
import sys

sys.path.insert(0, "samples/audit")
import analyze as a  # noqa: E402

ass, transcript = sys.argv[1], sys.argv[2]
events = []
for line in open(ass, encoding="utf-8"):
    if line.startswith("Dialogue:"):
        f = line.split(",", 9)
        h, m, s = f[1].split(":")
        events.append((int(h) * 3600 + int(m) * 60 + float(s), a.norm(re.sub(r"\{[^}]*\}", "", f[9]).split()[0])))
words = [(w["start"], a.norm(w["word"])) for s in json.load(open(transcript, encoding="utf-8"))["segments"] for w in s["words"]]
pairs, j = [], 0
for st, wd in events:
    for k in range(j, min(j + 15, len(words))):
        if words[k][1] == wd:
            pairs.append((st, (st - words[k][0]) * 1000))
            j = k + 1
            break
end = pairs[-1][0]
for q in range(4):
    chunk = [o for t, o in pairs if q * end / 4 <= t < (q + 1) * end / 4 + (q == 3)]
    print(f"quarter {q + 1}: n={len(chunk):3d}  median signed offset {statistics.median(chunk):+6.0f} ms "
          f"(+ = caption late)")

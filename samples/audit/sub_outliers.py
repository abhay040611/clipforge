"""List caption events whose start differs >0.5s from the spoken word (fresh transcript of the output)."""
import json
import sys

sys.path.insert(0, "samples/audit")
import analyze as a  # noqa: E402

ass, transcript = sys.argv[1], sys.argv[2]
ev = []
for line in open(ass, encoding="utf-8"):
    if line.startswith("Dialogue:"):
        f = line.split(",", 9)
        h, m, s = f[1].split(":")
        ev.append((int(h) * 3600 + int(m) * 60 + float(s), f[9].strip()))
tr = json.load(open(transcript, encoding="utf-8"))
ws = [(w["start"], a.norm(w["word"])) for s in tr["segments"] for w in s["words"]]
j = 0
for st, txt in ev:
    first = a.norm(txt.split()[0])
    for k in range(j, min(j + 15, len(ws))):
        if ws[k][1] == first:
            if abs(st - ws[k][0]) > 0.5:
                print(f'caption at {st:.2f}s "{txt[:70]}"  | word spoken at {ws[k][0]:.2f}s;',
                      "transcript around it:", [w[1] for w in ws[max(0, k - 4):k + 5]])
            j = k + 1
            break

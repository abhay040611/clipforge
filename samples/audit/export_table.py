"""Combine export checks + QC loudness/true-peak into one table."""
import json
import os

pre = json.load(open("config/presets.json"))
rows = [json.loads(line) for line in open("samples/audit/export_results.jsonl")]
keys = ["h264", "yuv420p", "aac_48k", "faststart", "decodes_clean", "streams_same_length"]
bad = 0
print(f"{'file':<42}{'dur s':>7}{'MB':>6}  h264 420p aac48 fast clean len   LUFS(tgt)   TP(max)   QC")
for r in rows:
    q = json.load(open(r["file"][:-4] + ".qc.json"))
    typ = os.path.basename(os.path.dirname(r["file"]))
    p = pre[typ]["loudness"]
    m = q["measured"]
    ok = (r["passed"] and q["passed"] and abs(m["lufs"] - p["target_lufs"]) <= 1.5
          and m["peak"] <= p["true_peak"] + 0.5)
    tp_strict = m["peak"] <= p["true_peak"]
    bad += not ok
    flags = "    ".join("Y" if r["checks"][k] else "N" for k in keys)
    print(f"{os.path.basename(r['file']):<42}{r['duration']:>7}{r['size_mb']:>6}   {flags}   "
          f"{m['lufs']:6.1f}({p['target_lufs']})  {m['peak']:5.1f}({p['true_peak']}){'' if tp_strict else '*'}"
          f"  {'PASS' if q['passed'] else 'FAIL'}{'' if ok else '  <-- PROBLEM'}")
    if r["decode_errors"]:
        print("     decode errors:", r["decode_errors"])
print(f"files: {len(rows)}  problems: {bad}   (* = true peak above the strict ceiling but inside QC's +0.5 dB tolerance)")

"""Check engine.render.sum_expr output parses in ffmpeg at 336, 1000 and 5000 cuts."""
import subprocess
import sys

sys.path.insert(0, ".")
from engine.render import sum_expr  # noqa: E402

for n in (336, 1000, 5000):
    t = [f"between(t,{i * 2},{i * 2 + 1})" for i in range(n)]
    open("samples/audit/expr_test.txt", "w").write(f"[0:a]aselect='{sum_expr(t)}',asetpts=N/SR/TB[a]")
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-t", "60", "-i",
                        "samples/audit/audit_30min.mp4", "-/filter_complex", "samples/audit/expr_test.txt",
                        "-map", "[a]", "-f", "null", "-"], capture_output=True, text=True)
    print(f"{n} cuts: {'OK' if p.returncode == 0 else 'FAIL ' + p.stderr[-200:]}")

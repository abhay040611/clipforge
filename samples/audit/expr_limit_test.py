"""Find how many between() terms ffmpeg's select expression can take, flat vs grouped."""
import subprocess

SRC = "samples/audit/audit_30min.mp4"


def terms(n):
    return [f"between(t,{i * 5:.4f},{i * 5 + 2.5:.4f})" for i in range(n)]


def flat(n):
    return "+".join(terms(n))


def grouped(n, size=50):
    t = terms(n)
    return "+".join("(" + "+".join(t[i:i + size]) + ")" for i in range(0, len(t), size))


def ok(expr):
    open("samples/audit/expr_test.txt", "w").write(f"[0:a]aselect='{expr}',asetpts=N/SR/TB[a]")
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-v", "error", "-t", "30", "-i", SRC,
                        "-/filter_complex", "samples/audit/expr_test.txt", "-map", "[a]", "-f", "null", "-"],
                       capture_output=True, text=True)
    return p.returncode == 0


for n in (100, 150, 200, 250, 300, 340, 500, 1000):
    print(f"{n:5d} terms  flat={'OK  ' if ok(flat(n)) else 'FAIL'}  grouped(50)={'OK' if ok(grouped(n)) else 'FAIL'}")

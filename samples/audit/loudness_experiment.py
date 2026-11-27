"""Compare loudness strategies on real test audio: which one lands on target within ±0.5 LU?"""
import json
import re
import subprocess
import sys

SRC = sys.argv[1]
I, TP = -14.0, -1.5


def ff(args):
    return subprocess.run(["ffmpeg", "-hide_banner", "-nostdin", "-y", *args], capture_output=True,
                          text=True, encoding="utf-8", errors="replace").stderr


def measure(path):
    s = ff(["-i", path, "-af", "ebur128=peak=true", "-f", "null", "-"])
    s = s[s.rfind("Summary:"):]
    return float(re.search(r"I:\s+(-?[\d.]+)", s).group(1)), float(re.search(r"Peak:\s+(-?[\d.]+)", s).group(1))


def loudnorm_measure(pre):
    chain = (pre + "," if pre else "") + f"loudnorm=I={I}:TP={TP}:LRA=11:print_format=json"
    s = ff(["-i", SRC, "-vn", "-af", chain, "-f", "null", "-"])
    return json.loads(s[s.rfind("{"):s.rfind("}") + 1])


def run(name, chain):
    out = f"samples/audit/loud_{name}.wav"
    ff(["-i", SRC, "-vn", "-af", chain + ",aresample=48000", out])
    lufs, peak = measure(out)
    print(f"{name:<28} {lufs:6.1f} LUFS  peak {peak:5.1f}  {'OK' if abs(lufs - I) <= 0.5 and peak <= TP + 0.5 else 'MISS'}")


def two_pass(pre):
    m = loudnorm_measure(pre)
    return ((pre + "," if pre else "") +
            f"loudnorm=I={I}:TP={TP}:LRA=11:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
            f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true")


comp = "acompressor=threshold=-24dB:ratio=3:attack=5:release=120:makeup=4"
print("source:", measure(SRC))
run("A_single_pass(current)", f"loudnorm=I={I}:TP={TP}:LRA=11")
run("B_two_pass_linear", two_pass(""))
run("C_compress+two_pass", two_pass(comp))
run("D_compress+limit+two_pass", two_pass(comp + ",alimiter=limit=0.7:level=false"))

comp2 = "acompressor=threshold=-30dB:ratio=4:attack=3:release=150:makeup=6"
run("E_strong_compress+two_pass", two_pass(comp2))

# F: measure -> gain -> fast limiter, corrected iteratively (what a mastering engineer does by hand)
lim = 10 ** ((TP - 0.5) / 20)
g = I - measure(SRC)[0]
for i in range(4):
    chain = f"{comp},volume={g:.2f}dB,alimiter=limit={lim:.4f}:attack=1:release=60:level=false"
    out = "samples/audit/loud_F.wav"
    ff(["-i", SRC, "-vn", "-af", chain + ",aresample=48000", out])
    lufs, peak = measure(out)
    print(f"F_iter{i} gain={g:+.1f}dB       {lufs:6.1f} LUFS  peak {peak:5.1f}")
    if abs(lufs - I) <= 0.3:
        break
    g += I - lufs

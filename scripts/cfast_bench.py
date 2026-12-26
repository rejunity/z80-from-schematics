#!/usr/bin/env python3
"""cfast_bench.py - cfast, the reference C model and four other C Z80
emulators on the same ZEXDOC instructions: the best of several interleaved
rounds of each (the process's CPU time), as ZEXDOC instructions a second
and the Z80 clock each would keep. Writes bench.json, bench.md (a Markdown
table) and bench.svg (bars: cfast's z80f_run and the four other emulators;
z80f_tick and the reference model are in the table only).

  scripts/cfast_bench.py [--bin build/bin] [--layouts "lto-pad-nopie ..."]
                         [--prog tests/zex/zexdoc.com]
                         [--instr 50000000] [--rounds 5] [--cpu N]
                         [--pick-rounds 2] [--pick-seconds 1.0]
                         [--cc CC] [--flags "-O3"] [--where TEXT]
                         [--out build/bench]
  scripts/cfast_bench.py --redraw --out DIR     bench.md and bench.svg again
                                                from DIR/bench.json

make cfast_bench builds every emulator with its own fast options in every
layout the compiler can make (cfast/bench/settings.mk: with or without
-flto, padded jumps, PIE; one directory of --bin each) and runs this
(cfast/BENCHMARK.md). Which layout runs an emulator fastest depends on the
CPU, and by more than the layouts differ on average, so each emulator's
layouts are timed first (--pick-rounds interleaved runs of about
--pick-seconds each) and the fastest is the one measured. --cc and --flags
say what all were built with, for the table's footnote.
Every emulator must run all the instructions, and their T-states must
agree within 0.5 % (floooh/chips and redcode count a prefix's end their
own way, which moves them by about 0.1 %): else it exits 1."""
import argparse
import datetime
import html
import json
import os
import platform
import re
import subprocess
import sys

# name, binary, what the caller steps through, about it (Markdown)
EMULATORS = [
    ("rz80 cfast, z80f_run", "zexfast", "half clock",
     "the phase engine generated from the C model's timing tables, steps back to back with the bus inlined (`cfast/`)"),
    ("rz80 cfast, z80f_tick", "zexrunner_fast", "half clock",
     "the same steps, one half clock per call, the pins in a word"),
    ("rz80 C model", "zexrunner", "half clock",
     "the reference model the RTL is checked against (`cmodel/`)"),
    ("floooh/chips", "bench_chips", "clock",
     "[floooh/chips](https://github.com/floooh/chips) `z80.h`: `z80_tick`, the pins in a word"),
    ("suzukiplan", "bench_suzukiplan", "instruction",
     "[suzukiplan/z80](https://github.com/suzukiplan/z80): `execute(1)`"),
    ("superzazu", "bench_superzazu", "instruction",
     "[superzazu/z80](https://github.com/superzazu/z80): `z80_step`"),
    ("redcode", "bench_redcode", "instruction",
     "[redcode/Z80](https://github.com/redcode/Z80): `z80_execute(1)`"),
]
REFERENCE = "zexrunner"       # its T-states are the stream every other must match
BASE = "zexfast"              # the column "against cfast"
# the chart leaves these out, the table has them: cfast is fastest as z80f_run, and the model is
# what it is generated from, so their two short bars say little next to the other emulators'
NOT_CHARTED = ("zexrunner_fast", "zexrunner")


def run(exe, prog, n, cpu):
    """(CPU seconds, instructions, T-states, final PC) of one run"""
    cmd = (["taskset", "-c", str(cpu)] if cpu is not None else []) + [exe, prog, str(n)]
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.stdout.read().decode(errors="replace")
    _, status, ru = os.wait4(p.pid, 0)      # taskset execs the emulator: the same process
    p.returncode = os.waitstatus_to_exitcode(status)
    instr = re.search(r"instructions executed: (\d+)", out)
    pc = re.search(r"final PC=([0-9A-F]{4})", out)
    ts = re.search(r"T-states: (\d+)", out)
    ph = re.search(r"(\d+) phases", out)
    if p.returncode not in (0, 3) or not instr or not pc or not (ts or ph) or "LIMIT REACHED" not in out:
        sys.exit(f"cfast_bench: {' '.join(cmd)} failed (exit {p.returncode}):\n{out[-1500:]}")
    t = int(ts.group(1)) if ts else int(ph.group(1)) / 2
    return ru.ru_utime + ru.ru_stime, int(instr.group(1)), t, pc.group(1)


def cpu_name():
    """the CPU's model name: /proc/cpuinfo on Linux, sysctl on macOS"""
    name = ""
    if os.path.exists("/proc/cpuinfo"):
        with open("/proc/cpuinfo") as f:
            name = next((l.split(":", 1)[1].strip() for l in f if l.startswith("model name")), "")
    elif sys.platform == "darwin":
        name = subprocess.run(["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"],
                              capture_output=True, text=True).stdout.strip()
    return name or platform.processor() or platform.machine()


def cpu_short(name):
    """Intel Core i7-7700 of Intel(R) Core(TM) i7-7700 CPU @ 3.60GHz, AMD EPYC 7763 of AMD EPYC 7763
    64-Core Processor: the CPU's name as a chart's title has room for it"""
    name = re.sub(r"\((R|TM|tm)\)", "", name)
    name = re.sub(r"\s+(CPU\b.*|@.*|\d+-Core Processor.*|Processor.*)$", "", name)
    return re.sub(r"\s+", " ", name).strip()


def machine(cc=None, where=None):
    cpu = cpu_name()
    cc = subprocess.run([cc or os.environ.get("CC", "cc"), "--version"], capture_output=True, text=True).stdout.split("\n")[0]
    where = where or (f"GitHub Actions ({os.environ.get('ImageOS', os.environ.get('RUNNER_OS', ''))})"
             if os.environ.get("GITHUB_ACTIONS") else platform.node())
    git = lambda *a: subprocess.run(["git", *a], capture_output=True, text=True).stdout.strip()
    return {"cpu": cpu, "cores": os.cpu_count(), "compiler": cc, "where": where,
            "commit": git("rev-parse", "--short", "HEAD"),
            "ref": os.environ.get("GITHUB_REF_NAME") or git("rev-parse", "--abbrev-ref", "HEAD"),
            "run": os.environ.get("GITHUB_RUN_ID", ""),
            "date": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}


def layout_words(layout, flags):
    """a layout in words: -O3 -flto, padded jumps, no PIE of lto-pad-nopie"""
    k = layout.split("-")
    return ", ".join(x for x in (flags + (" -flto" if "lto" in k else ""), "padded jumps" if "pad" in k else "",
                                 "no PIE" if "nopie" in k else "") if x)


def layouts_vary(layouts):
    """what the layouts differ in, in words: -flto, padded jumps, PIE"""
    k = {x for l in layouts for x in l.split("-")}
    v = [w for a, b, w in (("lto", "nolto", "-flto"), ("pad", "nopad", "padded jumps"), ("pie", "nopie", "PIE"))
         if a in k and b in k]
    return ", ".join(v)


def pick(a, layouts):
    """{binary: (its fastest layout, {layout: best seconds}, the instructions of a run)}"""
    chosen = {}
    for name, b, _, _ in EMULATORS:
        exe = {l: os.path.join(a.bin, l, b) for l in layouts}
        if len(layouts) == 1:
            chosen[b] = (layouts[0], {}, 0)
            continue
        # runs of about --pick-seconds, between a fifth of the instructions and all of them
        t, ni, _, _ = run(exe[layouts[0]], a.prog, a.instr // 5, a.cpu)
        n = int(min(a.instr, max(a.instr // 5, round(a.pick_seconds * ni / t / 1e6) * 1e6)))
        times, seen = {l: [] for l in layouts}, {}
        for _ in range(a.pick_rounds):
            for l in layouts:           # interleaved, as the rounds below
                cpu_s, ni, ts, pc = run(exe[l], a.prog, n, a.cpu)
                times[l].append(cpu_s)
                seen[l] = (ni, ts, pc)
        if len(set(seen.values())) != 1:
            sys.exit(f"cfast_bench: the builds of {b} do not run the same: {seen}")
        best = {l: min(v) for l, v in times.items()}
        fastest = min(best, key=best.get)
        chosen[b] = (fastest, best, n)
        print(f"cfast_bench: {name}: {layout_words(fastest, a.flags)} of {len(layouts)} builds, "
              f"{n / best[fastest] / 1e6:.1f} Minstr/s (the slowest {n / max(best.values()) / 1e6:.1f})", flush=True)
    return chosen


def compiler_short(line):
    """gcc 16.2.0 of the first line of gcc --version"""
    v = re.search(r"\d+\.\d+(\.\d+)?", line)
    return line.split(" (")[0].split(" version")[0] + (" " + v.group(0) if v else "")


def markdown(res, m, a):
    base = next(r for r in res if r["binary"] == BASE)
    rows = ["| Emulator | Sees every | ZEXDOC Minstr/s | Z80 clock | Against cfast |",
            "|---|---|---:|---:|---:|"]
    for r in res:
        name = f"**{r['name']}**" if r["binary"] == BASE else r["name"]
        rows.append(f"| {name} | {r['steps']} | {r['minstr']:.1f} | {r['mhz']:.0f} MHz | "
                    f"{r['minstr'] / base['minstr']:.2f}× |")
    n = len(a.layout_list)
    how = (f"{a.flags}, each emulator in the fastest of its {n} builds on this machine (with or without "
           f"{layouts_vary(a.layout_list)}: below)" if n > 1 else layout_words(a.layout_list[0], a.flags) if n else a.flags)
    rows += ["", f"The first {a.instr:,} instructions of ZEXDOC, the best of {a.rounds} rounds of each "
                 f"emulator's CPU time{'' if a.cpu is None else f' (on CPU {a.cpu})'}; Z80 clock: the T-states "
                 f"it emulates a second. {m['cpu']}, {m['compiler']}, {how}; {m['where']}, "
                 f"commit {m['commit']}, {m['date']}.", ""]
    rows += [f"- **{r['name']}**: {r['about']}" + (f"; built {r['build']}" if n > 1 else "") for r in res]
    return "\n".join(rows) + "\n"


def svg(res, m, a):
    """the table as bars, less NOT_CHARTED: Minstr/s, coloured by what the caller steps"""
    colour = {"half clock": "#1f55c0", "clock": "#2a9d8f", "instruction": "#8a8f98"}
    res = [r for r in res if r["binary"] not in NOT_CHARTED]
    W, left, top, row = 780, 176, 69, 30
    H = top + row * len(res) + 46
    top_v = max(r["minstr"] for r in res)
    scale = (W - left - 150) / top_v
    e = html.escape
    o = [f"<svg xmlns='http://www.w3.org/2000/svg' width='{W}' height='{H}' viewBox='0 0 {W} {H}' "
         f"font-family='Helvetica, Arial, sans-serif'>",
         f"<rect width='{W}' height='{H}' fill='white'/>",
         f"<text x='16' y='24' font-size='15' font-weight='bold' fill='#111'>{e(cpu_short(m['cpu']))}: C Z80 emulators "
         f"on ZEXDOC, million instructions a second</text>",
         f"<text x='16' y='42' font-size='11.5' fill='#555'>{e(compiler_short(m['compiler']))} "
         f"{e(a.flags)}{f', each in the fastest of its {len(a.layout_list)} builds here' if len(a.layout_list) > 1 else ''}; "
         f"best of {a.rounds} x {a.instr / 1e6:g}M instructions; Z80 clock in grey</text>",
         f"<text x='16' y='57' font-size='11.5' fill='#555'>{e(m['where'])}, commit {e(m['commit'])}, {e(m['date'])}</text>"]
    for k, r in enumerate(res):
        y = top + row * k
        w = max(r["minstr"] * scale, 1)
        bold = " font-weight='bold'" if r["binary"] == BASE else ""
        o += [f"<text x='{left - 8}' y='{y + 19}' font-size='13' text-anchor='end' fill='#111'{bold}>"
              f"{e(r['name'])}</text>",
              f"<rect x='{left}' y='{y + 6}' width='{w:.1f}' height='18' rx='2' fill='{colour[r['steps']]}'/>",
              f"<text x='{left + w + 6:.1f}' y='{y + 19}' font-size='12.5' fill='#111'>{r['minstr']:.1f}"
              f"<tspan dx='9' fill='#666'>{r['mhz']:.0f} MHz</tspan></text>"]
    y = top + row * len(res) + 22
    x = left
    for steps, c in colour.items():
        o += [f"<rect x='{x}' y='{y - 10}' width='12' height='12' rx='2' fill='{c}'/>",
              f"<text x='{x + 17}' y='{y}' font-size='12' fill='#333'>sees every {steps}</text>"]
        x += 170
    o.append("</svg>")
    return "\n".join(o) + "\n"


def run_of(b):
    """what markdown() and svg() ask of the arguments, from a bench.json: to draw a run again"""
    return argparse.Namespace(instr=b["instructions"], rounds=b["rounds"], cpu=b.get("cpu_pinned"),
                              flags=b.get("flags", "-O2"), layout_list=b.get("layouts", []))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--bin", default="build/bin")
    ap.add_argument("--prog", default="tests/zex/zexdoc.com")
    ap.add_argument("--instr", type=int, default=50_000_000)
    ap.add_argument("--rounds", type=int, default=5)
    ap.add_argument("--cpu", type=int, help="pin every run to this CPU (taskset)")
    ap.add_argument("--out", default="build/bench")
    ap.add_argument("--cc", help="the compiler the emulators were built with (default $CC, or cc)")
    ap.add_argument("--flags", default="-O2", help="the flags they were all built with")
    ap.add_argument("--where", help="where it runs, for the footnote (default: GitHub Actions and its image, or the host's name)")
    ap.add_argument("--layouts", default="", help="the directories of --bin that hold one build of every emulator "
                    "each, named of lto/nolto, pad/nopad, pie/nopie (none: the binaries are in --bin itself)")
    ap.add_argument("--pick-rounds", type=int, default=2, help="runs of each layout to choose the fastest by")
    ap.add_argument("--pick-seconds", type=float, default=1.0, help="about how long one of those runs takes")
    ap.add_argument("--redraw", action="store_true", help="measure nothing: write bench.md and bench.svg again "
                    "from the bench.json in --out")
    a = ap.parse_args()
    if a.redraw:
        b = json.load(open(os.path.join(a.out, "bench.json")))
        open(os.path.join(a.out, "bench.md"), "w").write(markdown(b["results"], b["machine"], run_of(b)))
        open(os.path.join(a.out, "bench.svg"), "w").write(svg(b["results"], b["machine"], run_of(b)))
        return 0
    a.layout_list = a.layouts.split()
    chosen = pick(a, a.layout_list) if a.layout_list else {b: ("", {}, 0) for _, b, _, _ in EMULATORS}
    times = {b: [] for _, b, _, _ in EMULATORS}
    seen = {}
    for k in range(a.rounds):
        for name, b, _, _ in EMULATORS:     # interleaved: a slow moment hits every emulator alike
            cpu_s, n, t, pc = run(os.path.join(a.bin, chosen[b][0], b), a.prog, a.instr, a.cpu)
            times[b].append(cpu_s)
            seen[b] = (n, t, pc)
        print(f"cfast_bench: round {k + 1} of {a.rounds}: "
              + ", ".join(f"{b} {times[b][-1]:.2f} s" for _, b, _, _ in EMULATORS), flush=True)
    t_ref = seen[REFERENCE][1]
    res = []
    for name, b, steps, about in EMULATORS:
        n, t, pc = seen[b]
        if abs(t - t_ref) > 0.005 * t_ref:
            sys.exit(f"cfast_bench: {b} ran {t:.0f} T-states, {REFERENCE} {t_ref:.0f}: not the same instructions")
        best = min(times[b])
        layout, picked, pick_n = chosen[b]
        res.append({"name": name, "binary": b, "steps": steps, "about": about, "cpu_s": times[b],
                    "best_s": best, "instructions": n, "tstates": t, "final_pc": pc,
                    "minstr": n / best / 1e6, "mhz": t / best / 1e6,
                    **({"layout": layout, "build": layout_words(layout, a.flags)} if layout else {}),
                    **({"layouts_minstr": {l: pick_n / v / 1e6 for l, v in picked.items()},
                        "layouts_instructions": pick_n} if picked else {})})
    m = machine(a.cc, a.where)
    os.makedirs(a.out, exist_ok=True)
    json.dump({"machine": m, "program": os.path.basename(a.prog), "instructions": a.instr, "rounds": a.rounds,
               "cpu_pinned": a.cpu, "flags": a.flags, "layouts": a.layout_list,
               "jcc_pad": any("pad" in r.get("layout", "").split("-") for r in res), "results": res},
              open(os.path.join(a.out, "bench.json"), "w"), indent=1)
    md = markdown(res, m, a)
    open(os.path.join(a.out, "bench.md"), "w").write(md)
    open(os.path.join(a.out, "bench.svg"), "w").write(svg(res, m, a))
    print(md)
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""cfast_tune.py - the build settings each emulator of make cfast_bench
runs fastest with, on this machine and these compilers.

Every emulator is built in every combination of the settings below and
timed on the same ZEXDOC instructions as scripts/cfast_bench.py times it
(the process's CPU time, the best of several rounds, the builds of one
emulator interleaved within a round, every run on one CPU):

  the compiler         every --cc NAME=PATH given (PATH is the C compiler;
                       the C++ one is found beside it)
  -O2 / -O3
  link time            without / with -flto (one file gains from it too:
                       the compiler then knows nothing else calls into it)
  jump padding         none / jumps padded off 32-byte boundaries (x86)
  position             the compiler's default (PIE) / -fno-pie -no-pie
  hardening            the compiler's default / off, where the compiler
                       hardens by default (stack protector, CET)
  the emulator's own   its compile-time options (OPTIONS below)

The emulator's own options are tried on each compiler's three fastest
builds, and the fastest set of them then gets every combination as well.
Then, on each compiler's fastest build, a few more switches one at a time
(EXTRAS, -march=native among them), and with --pgo the fastest build with
the compiler's profile of ZEXALL. A build that does not run the program to
the same instruction, T-state and PC as the others is left out, by name.

  scripts/cfast_tune.py [--cc gcc=cc --cc clang=clang] [--only redcode,chips]
                        [--rounds 3] [--cpu N] [--jobs N] [--seconds 1.0]
                        [--pgo] [--out build/tune]

make cfast_tune builds what the emulators include and runs this. It writes
tune.json (every build's times) and tune.md (per emulator: what make
cfast_bench measures now, the fastest build, and what each setting is
worth). "Now" is the fastest of the layouts make cfast_bench chooses from:
-O3, with or without -flto, padded jumps and PIE, the emulator's options as
cfast/bench/settings.mk gives them, with the first compiler. Nothing here
changes what make cfast_bench builds: settings.mk does."""
import argparse
import concurrent.futures
import hashlib
import itertools
import json
import os
import re
import shutil
import statistics
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import cfast_bench  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REFS = "scripts/refs"
CMODEL = sorted(f"cmodel/{f}" for f in os.listdir(os.path.join(ROOT, "cmodel")) if f.endswith(".c") and f != "z80_main.c")
RZ80_INC = ["-Icmodel", "-Icfast", "-Ibuild/cfast"]
REDCODE = ["-I" + REFS + "/redcode_z80", "-I" + REFS + "/redcode_z80/Zeta", "-DZ80_STATIC", "-DZ80_WITH_LOCAL_HEADER", "-DZ80_WITH_EXECUTE"]

# key (the binary cfast_bench.py runs), name, language, sources, fixed arguments, its options {name: arguments},
# the options make cfast_bench builds it with when cfast/bench/settings.mk names none
ENGINES = [
    ("zexfast", "rz80 cfast, z80f_run", "c", ["cfast/zexfast.c"], ["-std=c99"] + RZ80_INC, {"": []}, ""),
    ("zexrunner_fast", "rz80 cfast, z80f_tick", "c", ["scripts/zexrunner.c", "cfast/z80_fast.c", "cmodel/z80_sim.c"],
     ["-std=c99", "-DZ80_FAST"] + RZ80_INC, {"": []}, ""),
    ("zexrunner", "rz80 C model", "c", ["scripts/zexrunner.c"] + CMODEL, ["-std=c99", "-Icmodel"], {"": []}, ""),
    ("bench_chips", "floooh/chips", "c", ["cfast/bench/bench_chips.c"], ["-std=gnu11", "-I" + REFS], {"": []}, ""),
    ("bench_suzukiplan", "suzukiplan", "c++", ["cfast/bench/bench_suzukiplan.cpp"], ["-std=gnu++17", "-I" + REFS], {
        "as it comes": [],
        "no debug": ["-DZ80_DISABLE_DEBUG", "-DZ80_DISABLE_BREAKPOINT", "-DZ80_DISABLE_NESTCHECK"],
        "no debug, function pointers": ["-DZ80_DISABLE_DEBUG", "-DZ80_DISABLE_BREAKPOINT", "-DZ80_DISABLE_NESTCHECK",
                                        "-DZ80_NO_FUNCTIONAL"],
        "no debug, function pointers, no exceptions": ["-DZ80_DISABLE_DEBUG", "-DZ80_DISABLE_BREAKPOINT", "-DZ80_DISABLE_NESTCHECK",
                                                       "-DZ80_NO_FUNCTIONAL", "-DZ80_NO_EXCEPTION"],
        # not Z80_CALLBACK_WITHOUT_CHECK: it calls a clock callback the harness does not set
        "all that apply": ["-DZ80_DISABLE_DEBUG", "-DZ80_DISABLE_BREAKPOINT", "-DZ80_DISABLE_NESTCHECK", "-DZ80_NO_FUNCTIONAL",
                           "-DZ80_NO_EXCEPTION", "-DZ80_CALLBACK_PER_INSTRUCTION", "-DZ80_UNSUPPORT_16BIT_PORT"],
    }, "as it comes"),
    ("bench_superzazu", "superzazu", "c", ["cfast/bench/bench_superzazu.c"], ["-std=gnu11", "-I" + REFS], {"": []}, ""),
    ("bench_redcode", "redcode", "c", ["cfast/bench/bench_redcode.c", REFS + "/redcode_z80/Z80.c"], ["-std=gnu11"] + REDCODE, {
        "the oracles' (make lockstep)": ["-DZ80_WITH_Q", "-DZ80_WITH_PARITY_COMPUTATION", "-DZ80_WITH_SPECIAL_RESET", "-DZ80_WITH_FULL_IM0",
                               "-DZ80_WITH_UNOFFICIAL_RETI"],
        "its author's (issue 4)": ["-DZ80_WITH_FAST_R", "-DZ80_WITH_FULL_IM0", "-DZ80_WITH_Q", "-DZ80_WITH_ZILOG_NMOS_LD_A_IR_BUG"],
        "its author's, without FAST_R": ["-DZ80_WITH_FULL_IM0", "-DZ80_WITH_Q", "-DZ80_WITH_ZILOG_NMOS_LD_A_IR_BUG"],
        "its author's, Q as a flip-flop": ["-DZ80_WITH_FAST_R", "-DZ80_WITH_FULL_IM0", "-DZ80_WITH_QFF", "-DZ80_WITH_ZILOG_NMOS_LD_A_IR_BUG"],
        "its author's, precomputed DAA": ["-DZ80_WITH_FAST_R", "-DZ80_WITH_FULL_IM0", "-DZ80_WITH_Q", "-DZ80_WITH_ZILOG_NMOS_LD_A_IR_BUG",
                                          "-DZ80_WITH_PRECOMPUTED_DAA"],
        "FAST_R, Q and full IM 0": ["-DZ80_WITH_FAST_R", "-DZ80_WITH_Q", "-DZ80_WITH_FULL_IM0"],
        "FAST_R, Q and the LD A,I/R bug": ["-DZ80_WITH_FAST_R", "-DZ80_WITH_Q", "-DZ80_WITH_ZILOG_NMOS_LD_A_IR_BUG"],
        "FAST_R and Q": ["-DZ80_WITH_FAST_R", "-DZ80_WITH_Q"],
        "FAST_R alone": ["-DZ80_WITH_FAST_R"],
    }, "the oracles' (make lockstep)"),
]
# one of the layouts make cfast_bench chooses from (cfast/bench/settings.mk), as the flag settings below
# name it: the build a run's length is set by, and whose run of the program the others must repeat
NOW = {"opt": "-O3", "arch": "", "lto": "-flto", "pad": "pad", "pie": "-fno-pie -no-pie", "hard": ""}
SETTINGS_MK = {"bench_suzukiplan": "BENCH_SUZUKIPLAN", "bench_redcode": "BENCH_REDCODE"}


def now_options(key, options, default):
    """the name of the option set cfast/bench/settings.mk gives this emulator, added to `options` if it is a new one"""
    var = SETTINGS_MK.get(key)
    mk = open(os.path.join(ROOT, "cfast/bench/settings.mk")).read().replace("\\\n", " ") if var else ""
    m = re.search(rf"^{var}\s*:=(.*)$", mk, re.M) if var else None
    if not m:
        return default
    args = m.group(1).split()
    name = next((n for n, v in options.items() if sorted(v) == sorted(args)), "make cfast_bench's")
    options.setdefault(name, args)
    return name
EXTRAS = ["-fno-gcse", "-funroll-loops", "-falign-functions=32", "-fno-tree-vectorize", "-fomit-frame-pointer",
          "-fno-strict-aliasing", "-static", "-mtune=native", "-march=native"]
PAD = ("-mbranches-within-32B-boundaries", "-Wa,-mbranches-within-32B-boundaries")
HARD_OFF = ["-fno-stack-protector", "-fcf-protection=none"]


def sh(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, cwd=ROOT, **kw)


class Compiler:
    def __init__(self, name, path, tmp):
        self.name, self.c = name, path
        d, b = os.path.split(path)
        cxx = b.replace("clang", "clang++") if "clang" in b else b.replace("gcc", "g++") if "gcc" in b else "c++"
        self.cxx = os.path.join(d, cxx) if d else cxx
        self.version = sh([path, "--version"]).stdout.split("\n")[0]
        null = ["-x", "c", "-c", os.devnull, "-o", os.devnull, "-Werror"]
        self.pad = next((p for p in PAD if sh([path, p] + null).returncode == 0), None)
        self.lto = sh([path, "-flto"] + null).returncode == 0
        probe = os.path.join(tmp, f"probe_{name}.c")
        with open(probe, "w") as f:
            f.write("#include <stdio.h>\nint main(void){char b[64];if(!fgets(b,64,stdin))return 1;puts(b);return 0;}\n")
        asm = sh([path, "-O2", "-S", "-o", "-", probe]).stdout
        self.hardens = "stack_chk" in asm or "endbr" in asm

    def accepts(self, flag):
        return sh([self.c, flag, "-x", "c", "-c", os.devnull, "-o", os.devnull, "-Werror"]).returncode == 0


def flags_of(cc, s):
    """a build's compiler arguments from its settings"""
    f = [s["opt"]]
    f += [s["arch"]] if s["arch"] else []
    f += [s["lto"]] if s.get("lto") else []
    f += [cc.pad] if s["pad"] else []
    f += s["pie"].split() if s["pie"] else []
    f += HARD_OFF if s["hard"] else []
    f += s.get("extra", [])
    return f


def build(cc, eng, s, out, more=(), exe=None):
    """(the binary, its arguments in short, "") or (None, the command, the compiler's complaint)"""
    key, _, lang, srcs, fixed, options, _ = eng
    args = [cc.cxx if lang == "c++" else cc.c, "-w"] + fixed + options[s["options"]] + flags_of(cc, s) + list(more)
    tag = hashlib.sha1(" ".join([key] + args).encode()).hexdigest()[:12]
    again = exe is not None
    exe = exe or os.path.join(out, "bin", f"{key}.{cc.name}.{tag}")
    if again or not os.path.exists(exe):
        p = sh(args + srcs + ["-o", exe])
        if p.returncode:
            return None, " ".join(args), p.stderr[-800:]
    return exe, " ".join(a for a in args[1:] if not a.startswith(("-I", "-std", "-w"))), ""


def timed(exe, prog, n, cpu):
    return cfast_bench.run(exe, prog, n, cpu)


def say(s):
    """a build's settings in words"""
    w = [s["cc"], s["opt"]]
    w += ["native"] if s["arch"] else []
    w += ["LTO"] if s.get("lto") else []
    w += ["padded"] if s["pad"] else []
    w += ["no PIE"] if s["pie"] else []
    w += ["no hardening"] if s["hard"] else []
    w += s.get("extra", [])
    w += ["PGO"] if s.get("pgo") else []
    return " ".join(w) + (f"; {s['options']}" if s["options"] else "")


def measure(builds, prog, n, rounds, cpu, label):
    """each build's best time of `rounds`, the builds interleaved within a round"""
    for k in range(rounds):
        for b in builds:
            if len(b["s"]) > k:
                continue
            t, ni, ts, pc = timed(b["exe"], prog, n, cpu)
            b["s"].append(t)
            b.setdefault("seen", (ni, ts, pc))
            if b["seen"] != (ni, ts, pc):
                sys.exit(f"cfast_tune: {b['exe']} does not repeat itself: {b['seen']} then {(ni, ts, pc)}")
        print(f"  {label}: round {k + 1} of {rounds}, {len(builds)} builds", flush=True)
    for b in builds:
        b["best"] = min(b["s"])
        b["minstr"] = b["seen"][0] / b["best"] / 1e6


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--cc", action="append", help="NAME=PATH of a C compiler; several; default cc=$CC or cc")
    ap.add_argument("--only", help="emulators (binary names, or part of one), comma-separated")
    ap.add_argument("--prog", default="tests/zex/zexdoc.com")
    ap.add_argument("--train", default="tests/zex/zexall.com", help="the program --pgo profiles")
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--seconds", type=float, default=1.0, help="about how long one run should take")
    ap.add_argument("--cpu", type=int)
    ap.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    ap.add_argument("--pgo", action="store_true")
    ap.add_argument("--out", default="build/tune")
    a = ap.parse_args()
    out = os.path.join(ROOT, a.out)
    os.makedirs(os.path.join(out, "bin"), exist_ok=True)
    ccs = [Compiler(*x.split("=", 1), out) for x in (a.cc or ["cc=" + os.environ.get("CC", "cc")])]
    for c in ccs:
        print(f"cfast_tune: {c.name}: {c.version}; pads jumps: {c.pad or 'no'}; LTO: {'yes' if c.lto else 'no'}; "
              f"hardens by default: {'yes' if c.hardens else 'no'}", flush=True)
    by_name = {c.name: c for c in ccs}
    engines = [e for e in ENGINES if not a.only or any(x in e[0] for x in a.only.split(","))]
    doc = {"machine": cfast_bench.machine(), "compilers": {c.name: c.version for c in ccs}, "program": os.path.basename(a.prog),
           "rounds": a.rounds, "cpu_pinned": a.cpu, "engines": {}}
    pool = concurrent.futures.ThreadPoolExecutor(a.jobs)

    def built(eng, settings):
        """the builds of these settings that compile: [{"set", "exe", "args", "s": []}]"""
        got = list(pool.map(lambda s: build(by_name[s["cc"]], eng, s, out), settings))
        bs = []
        for s, (exe, args, err) in zip(settings, got):
            if exe:
                bs.append({"set": s, "exe": exe, "args": args, "s": []})
            else:
                print(f"  does not build: {say(s)}\n    {err.strip()[-300:]}", flush=True)
        return bs

    for eng in engines:
        key, name, lang, srcs, fixed, options, was_opt = eng
        was_opt = now_options(key, options, was_opt)
        print(f"cfast_tune: {name}", flush=True)
        # the instructions a run takes about --seconds for, from the settings it had
        was = dict(NOW, cc=ccs[0].name, options=was_opt, lto="-flto" if ccs[0].lto else "", pad="pad" if ccs[0].pad else "")
        b0 = built(eng, [was])
        t, ni, _, _ = timed(b0[0]["exe"], a.prog, 5_000_000, a.cpu)
        n = int(min(100e6, max(10e6, round(a.seconds * ni / t / 5e6) * 5e6)))
        def grid(opt):
            g = []
            for c in ccs:
                dims = {"opt": ["-O2", "-O3"], "arch": [""], "lto": ["", "-flto"] if c.lto else [""],
                        "pad": ["", "pad"] if c.pad else [""], "pie": ["", "-fno-pie -no-pie"], "hard": ["", "off"] if c.hardens else [""]}
                for v in itertools.product(*dims.values()):
                    g.append(dict(zip(dims, v), cc=c.name, options=opt))
            return g

        def same(new):
            """the builds that ran the program as the first build of this emulator did"""
            ok = [b for b in new if b["seen"] == ref[0]]
            for b in new:
                if b["seen"] != ref[0]:
                    print(f"  left out, ran differently ({b['seen']} for {ref[0]}): {say(b['set'])}", flush=True)
            return ok

        # every combination of the compiler's settings, with the options it had
        bs = built(eng, grid(was_opt))
        measure(bs, a.prog, n, a.rounds, a.cpu, "compiler settings")
        ref = [next(b["seen"] for b in bs if all(b["set"].get(k, "") == v for k, v in was.items()))]
        bs = same(bs)
        # its own options, on each compiler's three fastest builds
        if len(options) > 1:
            top = []
            for c in ccs:
                top += sorted((b for b in bs if b["set"]["cc"] == c.name), key=lambda b: b["best"])[:3]
            more = built(eng, [dict(b["set"], options=o) for b in top for o in options if o != was_opt])
            measure(more, a.prog, n, a.rounds, a.cpu, "its options")
            bs += same(more)
            # and every combination again with the fastest of them
            opt = min(bs, key=lambda b: b["best"])["set"]["options"]
            if opt != was_opt:
                have = {json.dumps(b["set"], sort_keys=True) for b in bs}
                more = built(eng, [s for s in grid(opt) if json.dumps(s, sort_keys=True) not in have])
                measure(more, a.prog, n, a.rounds, a.cpu, f"compiler settings, {opt}")
                bs += same(more)
        # a few more switches, one at a time, on each compiler's fastest
        ex = []
        for c in ccs:
            best = min((b for b in bs if b["set"]["cc"] == c.name), key=lambda b: b["best"])
            ex += [dict(best["set"], extra=[x]) for x in EXTRAS if c.accepts(x) and not (x == "-static" and best["set"]["pie"] == "")]
        more = built(eng, ex)
        measure(more, a.prog, n, a.rounds, a.cpu, "one more switch")
        bs += same(more)
        if a.pgo:
            best = min(bs, key=lambda b: b["best"])
            c = by_name[best["set"]["cc"]]
            prof, exe = os.path.join(out, "pgo", key), os.path.join(out, "bin", f"{key}.pgo")
            shutil.rmtree(prof, ignore_errors=True)
            os.makedirs(prof)
            # the same binary name for both builds: gcc names a profile after the file it is of
            gen, _, err = build(c, eng, best["set"], out, more=[f"-fprofile-generate={prof}"], exe=exe)
            use = None
            if gen:
                timed(gen, a.train, n, a.cpu)
                use = [f"-fprofile-use={prof}", "-fprofile-correction", "-Wno-missing-profile"]
                if "clang" in c.version:
                    tool = os.path.join(os.path.dirname(c.c), "llvm-profdata")
                    tool = tool if os.path.exists(tool) else shutil.which("llvm-profdata")
                    data = os.path.join(prof, "merged.profdata")
                    use = [f"-fprofile-use={data}"] if tool and sh([tool, "merge", "-o", data, prof]).returncode == 0 else None
                    err = "no llvm-profdata to merge the profile with"
            if use:
                exe, args, err = build(c, eng, best["set"], out, more=use, exe=exe)
                if exe:
                    b = {"set": dict(best["set"], pgo=True), "exe": exe, "args": args, "s": []}
                    again = {"set": best["set"], "exe": best["exe"], "args": best["args"], "s": []}
                    measure([b, again], a.prog, n, a.rounds, a.cpu, "profile-guided")
                    b["against"] = again["best"] / b["best"]
                    bs += same([b])
            if not use or not exe:
                print(f"  no profile-guided build: {err.strip()[-300:]}", flush=True)
        # what make cfast_bench measures: the fastest of the first compiler's -O3 layouts with these options
        before = min((b for b in bs if all(b["set"].get(k, "") == was[k] for k in ("cc", "opt", "arch", "hard", "options"))
                      and not b["set"].get("extra") and not b["set"].get("pgo")), key=lambda b: b["best"])
        doc["engines"][key] = {"name": name, "instructions": n, "now": say(before["set"]), "now_minstr": before["minstr"],
                               "builds": [{"settings": b["set"], "says": say(b["set"]), "args": b["args"], "cpu_s": b["s"],
                                           "minstr": b["minstr"], **({"pgo_gain": b["against"]} if "against" in b else {})}
                                          for b in sorted(bs, key=lambda b: b["best"])]}
        json.dump(doc, open(os.path.join(out, "tune.json"), "w"), indent=1)
        best = min((b for b in bs if not b["set"].get("pgo")), key=lambda b: b["best"])
        print(f"  now {before['minstr']:.1f} Minstr/s ({say(before['set'])}); fastest {best['minstr']:.1f} "
              f"({best['minstr'] / before['minstr']:.2f}x): {say(best['set'])}", flush=True)
    md = report(doc)
    open(os.path.join(out, "tune.md"), "w").write(md)
    print(md)
    return 0


def worth(builds, dim, on, off=""):
    """what a setting is worth: the median, over the builds that differ in it alone, of the speed with it
    against the speed without, and the range of that"""
    plain = [b for b in builds if not b["settings"].get("extra") and not b["settings"].get("pgo")]
    idx = {json.dumps({k: v for k, v in b["settings"].items() if k != dim}, sort_keys=True): b
           for b in plain if b["settings"].get(dim, "") == off}
    r = []
    for b in plain:
        if b["settings"].get(dim, "") == on:
            o = idx.get(json.dumps({k: v for k, v in b["settings"].items() if k != dim}, sort_keys=True))
            if o:
                r.append(b["minstr"] / o["minstr"])
    return (statistics.median(r), min(r), max(r), len(r)) if r else None


def report(doc):
    m = doc["machine"]
    on = "" if doc["cpu_pinned"] is None else f", on CPU {doc['cpu_pinned']}"
    o = ["# The fastest build of each emulator\n", f"{m['cpu']}; {'; '.join(doc['compilers'].values())}. The best of {doc['rounds']} "
         f"rounds of CPU time over ZEXDOC{on}; commit {m['commit']}, {m['date']}.\n",
         "| Emulator | Now, Minstr/s | Fastest | × | Fastest build |", "|---|---:|---:|---:|---|"]
    for e in doc["engines"].values():
        b = next(b for b in e["builds"] if not b["settings"].get("pgo"))
        o.append(f"| {e['name']} | {e['now_minstr']:.1f} | {b['minstr']:.1f} | {b['minstr'] / e['now_minstr']:.2f} | {b['says']} |")
    for e in doc["engines"].values():
        o += ["", f"## {e['name']}", "", f"Now (the fastest of make cfast_bench's layouts, with the first compiler): {e['now']}, {e['now_minstr']:.1f} Minstr/s. Runs of {e['instructions'] / 1e6:g}M instructions.", "",
              "| Build | Minstr/s | × now |", "|---|---:|---:|"]
        o += [f"| {b['says']} | {b['minstr']:.1f} | {b['minstr'] / e['now_minstr']:.2f} |" for b in e["builds"][:8]]
        per = {}
        for c in doc["compilers"]:
            bs = [b for b in e["builds"] if b["settings"]["cc"] == c and not b["settings"].get("pgo")]
            if bs:
                per[c] = bs[0]
        if len(per) > 1:
            o += ["", "Each compiler's fastest: " + "; ".join(f"{c} {b['minstr']:.1f}" for c, b in per.items()) + "."]
        rows = []
        for dim, on, what in (("opt", "-O3", "-O3 for -O2"), ("arch", "-march=native", "-march=native"), ("lto", "-flto", "-flto"),
                              ("pad", "pad", "padded jumps"), ("pie", "-fno-pie -no-pie", "no PIE"), ("hard", "off", "no hardening")):
            for c in doc["compilers"]:
                w = worth([b for b in e["builds"] if b["settings"]["cc"] == c], dim, on, "-O2" if dim == "opt" else "")
                if w:
                    rows.append(f"| {what} | {c} | {w[0]:.3f} | {w[1]:.3f} to {w[2]:.3f} | {w[3]} |")
        if rows:
            o += ["", "| Setting | Compiler | Worth (median) | Range | Pairs |", "|---|---|---:|---|---:|"] + rows
        opts = sorted({b["settings"]["options"] for b in e["builds"]})
        if len(opts) > 1:
            o += ["", "| Its options | Fastest build with them, Minstr/s |", "|---|---:|"]
            for x in sorted(opts, key=lambda x: -max(b["minstr"] for b in e["builds"] if b["settings"]["options"] == x)):
                o.append(f"| {x} | {max(b['minstr'] for b in e['builds'] if b['settings']['options'] == x and not b['settings'].get('pgo')):.1f} |")
        ex = [b for b in e["builds"] if b["settings"].get("extra")]
        if ex:
            o += ["", "| One more switch | Compiler | Against the same build without |", "|---|---|---:|"]
            for b in ex:
                base = {k: v for k, v in b["settings"].items() if k != "extra"}
                ref = next((r for r in e["builds"] if r["settings"] == base), None)
                if ref:
                    o.append(f"| {b['settings']['extra'][0]} | {b['settings']['cc']} | {b['minstr'] / ref['minstr']:.3f} |")
        for b in e["builds"]:
            if "pgo_gain" in b:
                o += ["", f"Profile-guided (trained on ZEXALL), on the fastest build: {b['minstr']:.1f} Minstr/s, {b['pgo_gain']:.2f}× that build."]
    return "\n".join(o) + "\n"


if __name__ == "__main__":
    sys.exit(main())

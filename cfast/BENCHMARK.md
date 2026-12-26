# cfast's speed

cfast is rz80's C model generated into a phase engine (`cfast/`). Every
half clock it shows the same pins as the model and the RTL (`make
cfast_identity` checks this phase by phase), for emulators of Z80 machines.
Here it runs next to the C Z80 emulators the project checks its model
against (`scripts/refs/`), on the same instructions.

![ZEXDOC, million instructions a second, per emulator](https://rejunity.github.io/z80-from-schematics/cfast-bench.svg)

The chart is the latest run of CI's `cfast-bench` job, which runs on every
push; it has cfast as `z80f_run` and the four other emulators, and leaves
`z80f_tick` and the C model to the table. The project's site shows it with
its table
([the C model, for emulators](https://rejunity.github.io/z80-from-schematics/#cfast)).
The table below is one run of it on GitHub's runner:

| Emulator | Sees every | ZEXDOC Minstr/s | Z80 clock | Against cfast |
|---|---|---:|---:|---:|
| **rz80 cfast, z80f_run** | half clock | 52.3 | 423 MHz | 1.00× |
| rz80 cfast, z80f_tick | half clock | 12.1 | 98 MHz | 0.23× |
| rz80 C model | half clock | 4.7 | 38 MHz | 0.09× |
| floooh/chips | clock | 33.5 | 271 MHz | 0.64× |
| suzukiplan | instruction | 145.1 | 1173 MHz | 2.77× |
| superzazu | instruction | 240.9 | 1948 MHz | 4.60× |
| redcode | instruction | 178.2 | 1439 MHz | 3.40× |

The first 50,000,000 instructions of ZEXDOC, the best of 5 rounds of each emulator's CPU time (on CPU 1); Z80 clock: the T-states it emulates a second. AMD EPYC 9V74 80-Core Processor, gcc (GCC) 16.2.0, -O3, each emulator in the fastest of its 8 builds on this machine (with or without -flto, padded jumps, PIE: below); GitHub Actions (ubuntu24), commit be76db3, 2026-12-26 11:22 UTC.

- **rz80 cfast, z80f_run**: the phase engine generated from the C model's timing tables, steps back to back with the bus inlined (`cfast/`); built -O3 -flto
- **rz80 cfast, z80f_tick**: the same steps, one half clock per call, the pins in a word; built -O3 -flto, padded jumps, no PIE
- **rz80 C model**: the reference model the RTL is checked against (`cmodel/`); built -O3 -flto, no PIE
- **floooh/chips**: [floooh/chips](https://github.com/floooh/chips) `z80.h`: `z80_tick`, the pins in a word; built -O3
- **suzukiplan**: [suzukiplan/z80](https://github.com/suzukiplan/z80): `execute(1)`; built -O3 -flto, padded jumps
- **superzazu**: [superzazu/z80](https://github.com/superzazu/z80): `z80_step`; built -O3 -flto, padded jumps, no PIE
- **redcode**: [redcode/Z80](https://github.com/redcode/Z80): `z80_execute(1)`; built -O3 -flto, no PIE

GitHub gives the job one of several CPUs, and the numbers and the ratios
follow it. In December 2026 the runs of this job and of the settings study
landed on an EPYC 7763, an EPYC 9V74 (above), an EPYC 9V45 and a Xeon
6975P-C: `z80f_run` ran 36, 52, 66 and 73 Minstr/s on them, and redcode
between 3.4 and 4.3 times that (5.2 times on an i7-7700). That is why each
emulator's build is chosen on the machine ([The builds](#the-builds)). The
macOS job (`macos.yml`) runs the same on Apple silicon with Apple's clang,
what a Mac builds with out of the box, and without holding a run to one
core; its table is in that job's summary, and the site shows it as a third
measurement.

For numbers that can be compared from one change to the next, the same
benchmark is kept from one machine that stays the same, an Intel Core
i7-7700: `make cfast_bench_ref`, run there by hand, writes
[`cfast/bench/ref/`](bench/ref/bench.md). The site shows all three, each
under its CPU's name.

![ZEXDOC, million instructions a second, per emulator, on the reference machine](bench/ref/bench.svg)

## The columns

- **Sees every**: how finely a machine around the emulator sees the bus.
  cfast and the rz80 C model run a half clock (one phase) at a time with the
  pins of each (`z80f_tick` one per call, `z80f_run` back to back with the
  machine's bus inlined into the steps), so a wait state, a bus request or
  an interrupt lands on the half clock it lands on in silicon.
  floooh/chips steps a clock (a T-state) with its pins; the other three
  run whole instructions and report the clocks they took.
- **ZEXDOC Minstr/s**: million instructions a second, over the first 50
  million of ZEXDOC.
- **Z80 clock**: the T-states it emulates a second, the clock of a Z80 it
  keeps up with (the original runs at 4 MHz).
- **Against cfast**: Minstr/s against `z80f_run`'s.

## How it is measured

`scripts/cfast_bench.py`, run by `make cfast_bench`:

- Every emulator runs in a harness of the same frame (`cfast/bench/`;
  rz80's own: `cfast/zexfast.c`, `scripts/zexrunner.c`): ZEXDOC at 0100,
  its BDOS calls caught at 0005. Each counts the instructions and tests
  for 0000 and 0005 inline after every one (`z80f_run`'s frame in its
  `ZF_BOUNDARY`). All must run the same instructions: their
  T-states agree within 0.5 % (floooh/chips and redcode end a prefixed
  instruction their own way, which moves them 0.1 %), or the script fails.
- The time is each process's own CPU time, the best of 5 rounds, with the
  emulators interleaved within each round and pinned to one CPU.
- Every emulator is built the way it runs fastest on the machine the
  benchmark runs on, rz80's code and the others alike
  ([The builds](#the-builds)): one compiler for all seven, each emulator's
  own compile-time options, and `-O3` in every layout the compiler can
  make of it: with or without `-flto`, with or without its jumps padded off
  32-byte boundaries, as a PIE or not (eight with gcc on x86, two with
  Apple's clang). The script first times the layouts of each emulator (two
  interleaved runs of about a second each) and then measures the fastest;
  the list under the table names it. The benchmark's binaries are their own
  (`build/bin/bench/`), apart from the project's `-O2` ones.
- Padded jumps are for Intel's JCC erratum (`JCC_PAD=` for none). Intel's
  microcode for it (Skylake-derived cores: 6th to 10th
  generation Core) keeps a 32-byte block whose jump crosses or ends on its
  boundary out of the decoded-uop cache, which costs each emulator what its
  code layout happens to cost it. On an i7-7700 at `-O2`, best of 3, padding
  made floooh/chips 13 % faster, superzazu 14 %, redcode 8 %, suzukiplan
  6 %, the C model 11 %, and `z80f_tick` 4 % slower; `z80f_run`, 7 % faster
  when that was measured, runs about as fast either way since its M-cycle
  end and ALU went inline (95.2 against 96.6 cycles an instruction). On a
  CPU without the erratum the padding only moves the code, which is one
  more layout to try.

Run it:

    make cfast_bench                                   # build/bench/bench.{md,json,svg}
    make cfast_bench CFAST_BENCH_ARGS="--cpu 3 --rounds 5 --instr 50000000"
    make cfast_bench_ref CFAST_BENCH_ARGS="--cpu 3"    # the reference machine's: cfast/bench/ref/, to commit

## The builds

`cfast/bench/settings.mk` says how `make cfast_bench` builds the seven: the
compiler, each emulator's own options, and the layouts to choose from. It
comes from `make cfast_tune` (`scripts/cfast_tune.py`), which builds every
emulator in every combination of compiler, `-O2` / `-O3`, `-flto`, padded
jumps, PIE and the emulator's own options, then tries a few more switches
and a profile-guided build on the fastest, and times them all on ZEXDOC.
It ran on three machines (2026-12-26): an i7-7700 with gcc 12.2, 14.3,
15.2 and 16.2 and clang 18.1 and 21.1 (about 1,400 builds), and two of
GitHub's runners, a Xeon 6975P-C and an EPYC 7763, with gcc 13.3, 14.2 and
16.2 and clang 18.1 (the workflow `bench-tune.yml`, started by hand).

On the i7-7700, ZEXDOC Minstr/s:

| Emulator | Until then: gcc 12, `-O2` | Now: gcc 16, its fastest layout |
|---|---:|---:|
| **rz80 cfast, z80f_run** | 40.8 | 45.5 |
| rz80 cfast, z80f_tick | 9.8 | 11.1 |
| rz80 C model | 3.5 | 3.9 |
| floooh/chips | 28.8 | 29.1 |
| suzukiplan | 55.8 | 131.4 |
| superzazu | 140.9 | 230.3 |
| redcode | 133.2 | 238.8 |

What the three machines agree on:

- **`-O3`**: suzukiplan 1.05 to 1.4× of `-O2` with gcc, superzazu 1.1×, the
  others the same either way.
- **`-flto` for `z80f_run`**: 1.4× (the EPYC) to 1.7× with any gcc, nothing
  with clang. It is one file, and gains because nothing else can call into
  it.
- **gcc 16** (below).
- **The emulators' own options** (below).
- `-march=native`, `-mtune=native`, `-funroll-loops`, `-fno-gcse`,
  `-falign-functions=32`, `-fno-tree-vectorize`, `-fomit-frame-pointer`,
  `-fno-strict-aliasing` and `-static` gain nothing that holds.

What they do not agree on is the rest: `-flto` for the other six, padded
jumps, PIE. Which of them makes an emulator fastest is what the code's
layout happens to cost on that CPU. gcc 16 at `-O3`, each emulator's
slowest and fastest of the eight layouts, and which the fastest is:

| Emulator | i7-7700 | Xeon 6975P-C | EPYC 7763 |
|---|---|---|---|
| **rz80 cfast, z80f_run** | 25.1 to 45.7: `-flto`, padded, no PIE | 43.2 to 72.5: `-flto`, padded, no PIE | 24.3 to 35.5: `-flto`, padded, no PIE |
| rz80 cfast, z80f_tick | 10.0 to 11.0: no PIE | 16.0 to 17.8: `-flto` | 8.7 to 9.4: `-flto`, padded, no PIE |
| rz80 C model | 3.3 to 3.9: `-flto`, padded | 4.6 to 5.1: `-flto`, padded | 3.3 to 3.5: `-flto`, no PIE |
| floooh/chips | 22.4 to 29.1: `-flto`, padded, no PIE | 34.7 to 48.0: none of them | 22.0 to 26.6: none of them |
| suzukiplan | 115.9 to 131.8: `-flto`, padded, no PIE | 159.0 to 178.3: `-flto`, padded, no PIE | 77.6 to 94.9: none of them |
| superzazu | 174.8 to 230.7: `-flto`, padded, no PIE | 290.4 to 308.0: `-flto`, padded, no PIE | 154.4 to 186.4: `-flto`, padded, no PIE |
| redcode | 112.7 to 238.4: `-flto`, no PIE | 195.7 to 296.6: `-flto`, padded | 103.5 to 133.6: `-flto` |

One layout for all, the i7's (`-flto`, padded, no PIE), left `z80f_tick`,
the C model and floooh/chips at 0.86 to 0.9 of their fastest on the Xeon,
and redcode at 0.87 and suzukiplan at 0.88 on the EPYC 7763. So `make
cfast_bench` builds all eight and measures each emulator's fastest on the
machine it runs on. On each of the three that is within 0.91 to 1.00 of
the fastest of the study's whole grid, `-O2` included.

The emulators' own options:

- **suzukiplan** with every option of its README that takes work out of an
  instruction. With gcc 16 at `-O3` on the i7: as it comes 71 Minstr/s; no
  debug messages, break points or call-nest handlers 83; the bus through
  function pointers instead of `std::function` 88; no exceptions 90; the
  clock callback once an instruction and 8-bit ports 136. Not
  `Z80_CALLBACK_WITHOUT_CHECK`: it calls a clock callback, and the harness
  has none.
- **redcode** with `Z80_WITH_FAST_R`, `Z80_WITH_Q` and
  `Z80_WITH_ZILOG_NMOS_LD_A_IR_BUG`: what its author asks for
  ([issue 4](https://github.com/rejunity/z80-from-schematics/issues/4)) less
  `Z80_WITH_FULL_IM0`. `Z80_WITH_FAST_R` is 1.05 to 1.08× on the i7 with
  every compiler and 1.18× on the EPYC 7763. Q, the LD A,I/R bug, the DAA
  table and Q as a flip-flop make no difference to its speed.
  `Z80_WITH_FULL_IM0` makes none either, except with gcc 16 on the two
  Intel machines, where it costs 240 → 197 and 295 → 247 Minstr/s; ZEXDOC
  takes no interrupt. The oracles (`make lockstep`, `make xy_study`) keep
  their own options, the Makefile's `REDCODE_FLAGS`.
- **floooh/chips** and **superzazu** have no options of their own.
- **No profile-guided build.** With gcc 16's profile of ZEXALL on the i7
  the C model ran 1.16× and `z80f_run` 1.03×, redcode and floooh/chips the
  same and superzazu and `z80f_tick` 0.9×; and the profile would be of the
  measured program's sibling.

The compiler, each emulator's fastest build with it (Minstr/s). The
i7-7700:

| Emulator | gcc 12.2 | gcc 14.3 | gcc 15.2 | gcc 16.2 | clang 18.1 | clang 21.1 |
|---|---:|---:|---:|---:|---:|---:|
| **rz80 cfast, z80f_run** | 45.6 | 47.0 | 47.9 | 46.2 | 26.3 | 28.7 |
| rz80 cfast, z80f_tick | 10.8 | 10.3 | 10.7 | 11.8 | 9.7 | 9.6 |
| rz80 C model | 3.8 | 3.9 | 3.9 | 4.1 | 3.6 | 3.2 |
| floooh/chips | 29.8 | 30.0 | 30.6 | 30.0 | 26.3 | 26.5 |
| suzukiplan | 138.2 | 133.9 | 133.2 | 135.8 | 140.8 | 142.7 |
| superzazu | 173.1 | 168.5 | 169.3 | 232.4 | 139.1 | 138.3 |
| redcode | 185.4 | 180.8 | 183.2 | 241.9 | 145.8 | 147.7 |

GitHub's runners (gcc 13.3, 14.2, 16.2 and clang 18.1 on each):

| Emulator | Xeon 6975P-C: gcc 13 | gcc 14 | gcc 16 | clang 18 | EPYC 7763: gcc 13 | gcc 14 | gcc 16 | clang 18 |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| **rz80 cfast, z80f_run** | 72.2 | 74.3 | 74.8 | 41.4 | 36.1 | 37.8 | 36.2 | 25.2 |
| rz80 cfast, z80f_tick | 16.3 | 16.8 | 19.7 | 16.3 | 9.2 | 9.3 | 9.4 | 9.2 |
| rz80 C model | 4.9 | 5.2 | 5.1 | 4.6 | 3.4 | 3.7 | 3.5 | 3.1 |
| floooh/chips | 47.5 | 48.4 | 48.0 | 42.1 | 26.8 | 28.1 | 26.7 | 24.4 |
| suzukiplan | 181.3 | 178.7 | 189.0 | 186.8 | 77.7 | 79.9 | 95.3 | 86.0 |
| superzazu | 229.6 | 233.9 | 314.7 | 195.0 | 134.3 | 132.6 | 192.2 | 109.8 |
| redcode | 244.7 | 236.3 | 324.2 | 192.9 | 134.9 | 132.4 | 147.0 | 97.2 |

gcc 16 is the benchmark's compiler (`BENCH_CC`): `gcc-16` where there is
one by that name, else `$(CC)`; CI takes it from nixpkgs. For rz80's own
code it is the fastest or level with the fastest on all three: `z80f_run`
the same with any gcc (within what the layout costs) and 0.55 to 0.7× of
that with clang; `z80f_tick` 1.1 to 1.2× of the other gcc's on the Intel
machines and the same on the EPYC; the C model within 6 % of
gcc 14 either way. It also builds superzazu 1.35 to 1.45× of any other,
redcode 1.3× on the Intel machines and 1.1× on the EPYC, and suzukiplan up
to 1.2× of the other gcc's; on the i7 suzukiplan runs 5 % faster with
clang 21.

    make cfast_bench BENCH_CC=/path/to/gcc             # another compiler
    make cfast_tune CFAST_TUNE_ARGS="--cc gcc16=gcc-16 --cc clang=clang --cpu 3 --pgo"
                                                       # build/tune/tune.{md,json}

## Kept up to date

CI's `cfast-bench` job runs it on every push, after `make cfast_identity`
has checked cfast against the model in every phase: the table is in the
job's summary and its artifact `cfast-bench` (90 days). `pages.yml` puts
main's latest one on the site with the chart above, beside the macOS
job's latest (its artifact `cfast-bench-macos`) and the reference
machine's. That one is not automatic: `make cfast_bench_ref` on the
machine, and commit `cfast/bench/ref/`.

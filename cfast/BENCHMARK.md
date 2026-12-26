# cfast's speed

cfast is rz80's C model generated into a phase engine (`cfast/`). Every
half clock it shows the same pins as the model and the RTL (`make
cfast_identity` checks this phase by phase), for emulators of Z80 machines.
Here it runs next to the C Z80 emulators the project checks its model
against (`scripts/refs/`), on the same instructions.

![ZEXDOC, million instructions a second, per emulator](https://rejunity.github.io/z80-from-schematics/cfast-bench.svg)

The chart is the latest run of CI's `cfast-bench` job, which runs on every
push; the project's site shows it with its table
([the C model, for emulators](https://rejunity.github.io/z80-from-schematics/#cfast)).
The table below is one run of it on GitHub's runner, from before every
emulator was built the way it runs fastest ([The builds](#the-builds)):

| Emulator | Sees every | ZEXDOC Minstr/s | Z80 clock | Against cfast |
|---|---|---:|---:|---:|
| **rz80 cfast, z80f_run** | half clock | 35.1 | 284 MHz | 1.00× |
| rz80 cfast, z80f_tick | half clock | 8.8 | 71 MHz | 0.25× |
| rz80 C model | half clock | 3.6 | 29 MHz | 0.10× |
| floooh/chips | clock | 25.2 | 203 MHz | 0.72× |
| suzukiplan | instruction | 48.6 | 393 MHz | 1.39× |
| superzazu | instruction | 107.0 | 865 MHz | 3.05× |
| redcode | instruction | 102.6 | 829 MHz | 2.93× |

The first 50,000,000 instructions of ZEXDOC, the best of 5 rounds of each emulator's CPU time (on CPU 1); Z80 clock: the T-states it emulates a second. AMD EPYC 7763 64-Core Processor, cc (Ubuntu 13.3.0-6ubuntu2~24.04.1) 13.3.0, -O2, jumps padded off 32-byte boundaries; GitHub Actions (ubuntu24), commit 780418a, 2026-10-24 16:02 UTC.

- **rz80 cfast, z80f_run**: the phase engine generated from the C model's timing tables, steps back to back with the bus inlined (`cfast/`)
- **rz80 cfast, z80f_tick**: the same steps, one half clock per call, the pins in a word
- **rz80 C model**: the reference model the RTL is checked against (`cmodel/`)
- **floooh/chips**: [floooh/chips](https://github.com/floooh/chips) `z80.h`: `z80_tick`, the pins in a word
- **suzukiplan**: [suzukiplan/z80](https://github.com/suzukiplan/z80): `execute(1)`
- **superzazu**: [superzazu/z80](https://github.com/superzazu/z80): `z80_step`
- **redcode**: [redcode/Z80](https://github.com/redcode/Z80): `z80_execute(1)`

GitHub's runners differ from run to run, and so do the ratios: on this
code `z80f_run` ran 1.39× floooh/chips on the EPYC 7763 above, 1.60× on
a Xeon Platinum 8573C, and 1.38-1.47× on the macOS job's Apple M1
virtual machine.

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
- Every emulator is built the way it runs fastest, rz80's code and the
  others alike: one compiler and one set of flags for all seven, and each
  emulator's own compile-time options ([The builds](#the-builds)). The
  benchmark's binaries are their own (`build/bin/bench/`), apart from the
  project's `-O2` ones.
- On x86 they all build with their jumps padded off 32-byte boundaries
  (probed; `JCC_PAD=` for none). Intel's
  microcode for the JCC erratum (Skylake-derived cores: 6th to 10th
  generation Core) keeps a 32-byte block whose jump crosses or ends on its
  boundary out of the decoded-uop cache, which costs each emulator what its
  code layout happens to cost it. On an i7-7700, best of 3, padding made
  floooh/chips 13 % faster, superzazu 14 %, redcode 8 %, suzukiplan 6 %,
  the C model 11 %, and `z80f_tick` 4 % slower; `z80f_run`, 7 % faster
  when that was measured, runs about as fast either way since its M-cycle
  end and ALU went inline (95.2 against 96.6 cycles an instruction).

Run it:

    make cfast_bench                                   # build/bench/bench.{md,json,svg}
    make cfast_bench CFAST_BENCH_ARGS="--cpu 3 --rounds 5 --instr 50000000"

## The builds

`cfast/bench/settings.mk` says how `make cfast_bench` builds the seven. It
comes from `make cfast_tune` (`scripts/cfast_tune.py`), which builds every
emulator in every combination of compiler, `-O2` / `-O3`, `-flto`, padded
jumps, PIE and the emulator's own options, then tries a few more switches
and a profile-guided build on the fastest, and times them all on ZEXDOC.
On an i7-7700 with gcc 12.2, 14.3, 15.2 and 16.2 and clang 18.1 and 21.1
(2026-12-26, about 1,400 builds, ZEXDOC Minstr/s):

| Emulator | Until then: gcc 12, `-O2` | The settings, gcc 12 | The settings, gcc 16 |
|---|---:|---:|---:|
| **rz80 cfast, z80f_run** | 40.8 | 44.7 | 45.9 |
| rz80 cfast, z80f_tick | 9.8 | 9.8 | 10.8 |
| rz80 C model | 3.5 | 3.8 | 3.7 |
| floooh/chips | 28.8 | 28.1 | 29.2 |
| suzukiplan | 55.8 | 132.8 | 132.7 |
| superzazu | 140.9 | 168.0 | 231.0 |
| redcode | 133.2 | 179.0 | 233.9 |

The settings:

- **`-O3 -flto`, jumps padded, no PIE (`-fno-pie -no-pie`), for all
  seven.** Each emulator's own fastest build was within a few per cent of
  this one, and which flags it had differed from compiler to compiler: the
  cost of where the code happened to land. What holds on every compiler:
  `-O3` for superzazu (1.2×) and suzukiplan (1.3×); `-flto` for redcode
  (1.2×, gcc 16 1.5×), `z80f_run` (1.7× with gcc; it is one file, and gains
  because nothing else can call into it), the C model and superzazu (1.1×);
  padded jumps as above; no PIE for `z80f_run` (1.05×). `-march=native`,
  `-mtune=native`, `-funroll-loops`, `-fno-gcse`, `-falign-functions=32`,
  `-fno-tree-vectorize`, `-fomit-frame-pointer`, `-fno-strict-aliasing` and
  `-static` gained nothing that held.
- **suzukiplan** with every option of its README that takes work out of an
  instruction. With gcc 16 at `-O3`: as it comes 71 Minstr/s; no debug
  messages, break points or call-nest handlers 83; the bus through function
  pointers instead of `std::function` 88; no exceptions 90; the clock
  callback once an instruction and 8-bit ports 136. Not
  `Z80_CALLBACK_WITHOUT_CHECK`: it calls a clock callback, and the harness
  has none.
- **redcode** with `Z80_WITH_FAST_R`, `Z80_WITH_Q` and
  `Z80_WITH_ZILOG_NMOS_LD_A_IR_BUG`: what its author asks for
  ([issue 4](https://github.com/rejunity/z80-from-schematics/issues/4)) less
  `Z80_WITH_FULL_IM0`. `Z80_WITH_FAST_R` is 1.05 to 1.08× on every
  compiler; the other options make no difference to its speed, except
  `Z80_WITH_FULL_IM0` with gcc 16 (240 → 197 Minstr/s), and ZEXDOC takes no
  interrupt. The oracles (`make lockstep`, `make xy_study`) keep their own
  options, the Makefile's `REDCODE_FLAGS`.
- **floooh/chips** and **superzazu** have no options of their own.
- **No profile-guided build.** With gcc 16's profile of ZEXALL the C model
  ran 1.16× and `z80f_run` 1.03×, redcode and floooh/chips the same and
  superzazu and `z80f_tick` 0.9×; and the profile would be of the measured
  program's sibling.

The compiler, each emulator's fastest build with it (Minstr/s):

| Emulator | gcc 12.2 | gcc 14.3 | gcc 15.2 | gcc 16.2 | clang 18.1 | clang 21.1 |
|---|---:|---:|---:|---:|---:|---:|
| **rz80 cfast, z80f_run** | 45.6 | 47.0 | 47.9 | 46.2 | 26.3 | 28.7 |
| rz80 cfast, z80f_tick | 10.8 | 10.3 | 10.7 | 11.8 | 9.7 | 9.6 |
| rz80 C model | 3.8 | 3.9 | 3.9 | 4.1 | 3.6 | 3.2 |
| floooh/chips | 29.8 | 30.0 | 30.6 | 30.0 | 26.3 | 26.5 |
| suzukiplan | 138.2 | 133.9 | 133.2 | 135.8 | 140.8 | 142.7 |
| superzazu | 173.1 | 168.5 | 169.3 | 232.4 | 139.1 | 138.3 |
| redcode | 185.4 | 180.8 | 183.2 | 241.9 | 145.8 | 147.7 |

gcc 16 is the benchmark's compiler (`BENCH_CC`): `gcc-16` where there is
one by that name, else `$(CC)`; CI takes it from nixpkgs. It builds rz80's
own code fastest: `z80f_tick` and the C model about 1.1× of the other
gcc's, `z80f_run` the same with any gcc (within what the layout costs), and
with clang on x86 only 0.6× of that. It also builds redcode and superzazu
1.3× of any other; suzukiplan runs 5 % faster with clang 21.

    make cfast_bench BENCH_CC=/path/to/gcc             # another compiler
    make cfast_tune CFAST_TUNE_ARGS="--cc gcc16=gcc-16 --cc clang=clang --cpu 3 --pgo"
                                                       # build/tune/tune.{md,json}

## Kept up to date

CI's `cfast-bench` job runs it on every push, after `make cfast_identity`
has checked cfast against the model in every phase: the table is in the
job's summary and its artifact `cfast-bench` (90 days). `pages.yml` puts
main's latest one on the site with the chart above.

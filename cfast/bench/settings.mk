# cfast/bench/settings.mk - how make cfast_bench builds each emulator: what
# make cfast_tune (scripts/cfast_tune.py) found to run each fastest. The
# Makefile includes this; cfast/BENCHMARK.md has the measurements.
#
# The study ran on an i7-7700 (gcc 12.2, 14.3, 15.2, 16.2, clang 18.1, 21.1)
# and on two of GitHub's runners, a Xeon 6975P-C and an EPYC 7763 (gcc 13.3,
# 14.2, 16.2, clang 18.1), 2026-12-26. The three agree on:
#
#   -O3              suzukiplan 1.05 to 1.4x of -O2 with gcc, superzazu
#                    1.1x; the others the same either way
#   -flto            z80f_run 1.4 to 1.7x with gcc: one file gains too,
#                    since nothing else can call into it
#   gcc 16           below
#   the emulators' own options, below
#
# and on none of -march=native, -mtune=native, -funroll-loops, -fno-gcse,
# -falign-functions=32, -fno-tree-vectorize, -fomit-frame-pointer,
# -fno-strict-aliasing or -static. They do not agree on -flto for the other
# six, padded jumps or PIE: which of these makes an emulator fastest is
# what its code's layout costs on that CPU (redcode's eight -O3 builds with
# gcc 16: 113 to 238 Minstr/s on the i7, 104 to 134 on the EPYC, and not
# the same one fastest). So every emulator is built in all of them, and
# the benchmark measures each in its fastest (the layouts, below).

# The compiler: gcc 16 where there is one by that name, else $(CC).
# For rz80's own code gcc 16 is the fastest or level with the fastest on all
# three machines (z80f_run the same with any gcc, and 0.55 to 0.7x of that
# with clang on x86; z80f_tick 1.1 to 1.2x of gcc 12 to 15 on the Intel
# ones; the C model within 6 % of gcc 14 either way), and it builds
# superzazu 1.35 to 1.45x of any other and redcode 1.1 to 1.3x.
#   make cfast_bench BENCH_CC=/path/to/gcc
ifeq ($(origin BENCH_CC),undefined)
BENCH_CC := $(or $(shell command -v gcc-16 2>/dev/null),$(CC))
endif
# the C++ compiler beside it (suzukiplan): gcc -> g++, clang -> clang++, cc -> c++
ifeq ($(origin BENCH_CXX),undefined)
BENCH_CXX := $(shell echo '$(BENCH_CC)' | sed -E 's,(^|/)gcc([^/]*)$$,\1g++\2,; s,(^|/)clang([^/]*)$$,\1clang++\2,; s,(^|/)cc$$,\1c++,')
endif

# $(call bench_try,FLAGS): FLAGS if $(BENCH_CC) compiles and links a program
# with them without a word of complaint, else nothing
bench_try = $(shell mkdir -p $(BUILD) && echo 'int main(void){return 0;}' | \
  $(BENCH_CC) $(1) -Werror -x c - -o $(BUILD)/.bench_try 2>&1 | grep -q . || echo '$(1)')
bench_comma := ,

# The layouts. Every emulator is built with -O3 in each combination of these
# three that $(BENCH_CC) can make, and scripts/cfast_bench.py measures the
# one that runs it fastest on the machine at hand:
#   lto / nolto      -flto
#   pad / nopad      jumps padded off 32-byte boundaries (the Makefile's
#                    JCC_PAD, which is $(CC)'s): clang's option, else GNU
#                    as's; JCC_PAD= for none
#   nopie / pie      -fno-pie -no-pie
# The compiler is asked only when a benchmark binary is a goal.
BENCH_BIN := $(BIN)/bench
BENCH_O   := -O3
ifneq ($(filter cfast_bench $(BENCH_BIN)/%,$(MAKECMDGOALS)),)
# =auto: the same code, its parts compiled side by side (gcc; clang has no such)
BENCH_LTO   := $(or $(call bench_try,-flto=auto),$(call bench_try,-flto))
ifeq ($(origin JCC_PAD),file)
BENCH_PAD   := $(or $(call bench_try,-mbranches-within-32B-boundaries),$(call bench_try,-Wa$(bench_comma)-mbranches-within-32B-boundaries))
else
BENCH_PAD   := $(JCC_PAD)
endif
BENCH_NOPIE := $(call bench_try,-fno-pie -no-pie)
endif
BENCH_LAYOUTS := $(foreach l,$(if $(BENCH_LTO),lto) nolto,$(foreach p,$(if $(BENCH_PAD),pad) nopad,$(foreach e,$(if $(BENCH_NOPIE),nopie) pie,$(l)-$(p)-$(e))))
# $(call bench_flags,LAYOUT): its compiler flags
bench_flags = $(BENCH_O) $(if $(findstring nolto,$(1)),,$(BENCH_LTO)) $(if $(findstring nopad,$(1)),,$(BENCH_PAD)) $(if $(findstring nopie,$(1)),$(BENCH_NOPIE))

# suzukiplan: every option of its README that takes work out of an
# instruction (gcc 16, -O3, the i7: 71 -> 136 Minstr/s): no debug messages, break
# points or call-nest handlers; the bus through function pointers, not
# std::function; no exceptions; the clock callback once an instruction;
# ports of 8 bits. Not Z80_CALLBACK_WITHOUT_CHECK: it calls a clock
# callback, which the harness does not have.
BENCH_SUZUKIPLAN := -DZ80_DISABLE_DEBUG -DZ80_DISABLE_BREAKPOINT -DZ80_DISABLE_NESTCHECK \
  -DZ80_NO_FUNCTIONAL -DZ80_NO_EXCEPTION -DZ80_CALLBACK_PER_INSTRUCTION -DZ80_UNSUPPORT_16BIT_PORT

# redcode: what its author asks for (issue 4), less Z80_WITH_FULL_IM0.
# Z80_WITH_FAST_R is 1.05 to 1.18x. Q, the LD A,I/R bug, the DAA table and
# Q as a flip-flop make no difference to its speed; Z80_WITH_FULL_IM0 makes
# none either except with gcc 16 on the Intel machines, where it costs
# 240 -> 197 and 295 -> 247 Minstr/s, and ZEXDOC takes no interrupt. The
# oracles (make lockstep, make xy_study) keep the Makefile's REDCODE_FLAGS.
BENCH_REDCODE := -DZ80_WITH_FAST_R -DZ80_WITH_Q -DZ80_WITH_ZILOG_NMOS_LD_A_IR_BUG

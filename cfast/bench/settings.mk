# cfast/bench/settings.mk - how make cfast_bench builds each emulator: the
# fastest build of each that make cfast_tune (scripts/cfast_tune.py) found.
# The Makefile includes this; cfast/BENCHMARK.md has the measurements.
#
# One recipe serves all seven. On an i7-7700 with gcc 12.2, 14.3, 15.2 and
# 16.2 and clang 18.1 and 21.1 (2026-12-26) it is within a few per cent of
# each emulator's own fastest build, and the rest is what the code's layout
# happens to cost on one machine:
#
#   -O3              superzazu 1.2x of -O2 with gcc, suzukiplan 1.3x; the
#                    others the same either way
#   -flto            redcode 1.2x (gcc 16: 1.5x), z80f_run 1.7x with gcc,
#                    the C model 1.1x, superzazu 1.1x; one file gains too,
#                    since nothing else can call into it
#   padded jumps     the C model 1.15x, floooh/chips 1.1x, superzazu 1.1x on
#                    a CPU with Intel's JCC erratum; nothing elsewhere
#   no PIE           z80f_run 1.05x, the others 1.0 to 1.03x
#
# and none of -march=native, -mtune=native, -funroll-loops, -fno-gcse,
# -falign-functions=32, -fno-tree-vectorize, -fomit-frame-pointer,
# -fno-strict-aliasing or -static made a gain that held on every compiler.

# The compiler: gcc 16 where there is one by that name, else $(CC).
# gcc 16 builds rz80's own code fastest (z80f_tick and the C model 1.1x of
# gcc 12 to 15; z80f_run the same with any gcc of these, and with clang on
# x86 only 0.6x of that), and redcode and superzazu 1.3x of any other.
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
# instruction (gcc 16, -O3: 71 -> 136 Minstr/s): no debug messages, break
# points or call-nest handlers; the bus through function pointers, not
# std::function; no exceptions; the clock callback once an instruction;
# ports of 8 bits. Not Z80_CALLBACK_WITHOUT_CHECK: it calls a clock
# callback, which the harness does not have.
BENCH_SUZUKIPLAN := -DZ80_DISABLE_DEBUG -DZ80_DISABLE_BREAKPOINT -DZ80_DISABLE_NESTCHECK \
  -DZ80_NO_FUNCTIONAL -DZ80_NO_EXCEPTION -DZ80_CALLBACK_PER_INSTRUCTION -DZ80_UNSUPPORT_16BIT_PORT

# redcode: what its author asks for (issue 4), less Z80_WITH_FULL_IM0.
# Z80_WITH_FAST_R is 1.05 to 1.08x on every compiler. Q, the LD A,I/R bug,
# the DAA table and Q as a flip-flop make no difference to its speed;
# Z80_WITH_FULL_IM0 makes none either except with gcc 16, where it costs
# 240 -> 197 Minstr/s, and ZEXDOC takes no interrupt. The oracles (make
# lockstep, make xy_study) keep the Makefile's REDCODE_FLAGS.
BENCH_REDCODE := -DZ80_WITH_FAST_R -DZ80_WITH_Q -DZ80_WITH_ZILOG_NMOS_LD_A_IR_BUG

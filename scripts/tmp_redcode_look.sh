#!/bin/bash
# tmp_redcode_look.sh <gcc 16> <out dir> [cpu]: redcode and superzazu of make
# cfast_bench built with and without gcc 16's -fspeculatively-call-stored-
# functions, what the compiler made of the memory callbacks in each, and
# each one's speed on this machine. A one-off look, not part of the project.
set -eu
CC=$1; OUT=$2; CPU=${3:-1}
mkdir -p "$OUT"
R=scripts/refs
RC_INC="-I$R/redcode_z80 -I$R/redcode_z80/Zeta -DZ80_STATIC -DZ80_WITH_LOCAL_HEADER -DZ80_WITH_EXECUTE"
RC_OPT="-DZ80_WITH_FAST_R -DZ80_WITH_Q -DZ80_WITH_ZILOG_NMOS_LD_A_IR_BUG"
NOSPEC=-fno-speculatively-call-stored-functions
rc() { n=$1; shift; $CC -std=gnu11 "$@" -w $RC_INC $RC_OPT cfast/bench/bench_redcode.c $R/redcode_z80/Z80.c -o "$OUT/$n"; }
sz() { n=$1; shift; $CC -std=gnu11 "$@" -w -I$R cfast/bench/bench_superzazu.c -o "$OUT/$n"; }
rc rc_lto_nopie        -O3 -flto=auto -fno-pie -no-pie
rc rc_lto_nopie_nospec -O3 -flto=auto -fno-pie -no-pie $NOSPEC
rc rc_lto_pie          -O3 -flto=auto
rc rc_lto_pie_nospec   -O3 -flto=auto $NOSPEC
rc rc_nolto_nopie      -O3 -fno-pie -no-pie
# where the handlers sit: one to a 64-byte line, or to 32 bytes
rc rc_lto_nopie_a64        -O3 -flto=auto -fno-pie -no-pie -falign-functions=64
rc rc_lto_nopie_a32        -O3 -flto=auto -fno-pie -no-pie -falign-functions=32
rc rc_lto_nopie_nospec_a64 -O3 -flto=auto -fno-pie -no-pie $NOSPEC -falign-functions=64
rc rc_lto_pie_a64          -O3 -flto=auto -falign-functions=64
rc rc_lto_pie_a32          -O3 -flto=auto -falign-functions=32
rc rc_lto_pie_nospec_a64   -O3 -flto=auto $NOSPEC -falign-functions=64
rc rc_nolto_nopie_a64      -O3 -fno-pie -no-pie -falign-functions=64
sz sz_nopie            -O3 -fno-pie -no-pie
sz sz_nopie_nospec     -O3 -fno-pie -no-pie $NOSPEC
sz sz_pie              -O3
sz sz_pie_nospec       -O3 $NOSPEC
lscpu | sed -n 's/^Model name: *//p'
$CC --version | head -1
printf '%-20s %-13s %-26s %-9s %s\n' build ".text sha256" "redcode's LD r,(HL)" "ind.calls" "pointer checks"
for f in "$OUT"/rc_* "$OUT"/sz_*; do
  n=$(basename "$f")
  objdump -d --no-show-raw-insn "$f" > "$f.s"
  objcopy -O binary --only-section=.text "$f" "$f.text"
  sha=$(sha256sum "$f.text" | cut -c1-12); rm "$f.text"
  # the handler of LD r,(HL): a call through the pointer before its first ret, or the read inline
  how=$(awk '/<ld_J_vhl>:/{p=1} p&&/call +\*/{print "calls through the pointer"; exit} p&&/ret/{print "reads memory inline"; exit}' "$f.s")
  # a callback's address compared with a register: the check in front of an inlined callback
  rd=$(awk '/^[0-9a-f]+ <(rd|wr|in_|out_|rb|wb|port_in|port_out)>:/{print $1}' "$f.s" | sed 's/^0*//' | paste -sd'|')
  checks=$(grep -Ec "(cmp|lea) .*(\\\$0x($rd)\\b|# ($rd) <)" "$f.s" || true)
  printf '%-20s %-13s %-26s %-9s %s\n' "$n" "$sha" "${how:--}" "$(grep -c 'call \+\*' "$f.s")" "$checks"
done
python3 - "$OUT" "$CPU" <<'PY'
import glob, os, subprocess, sys
out, cpu = sys.argv[1], sys.argv[2]
exes = sorted(f for f in glob.glob(out + "/rc_*") + glob.glob(out + "/sz_*") if not f.endswith(".s"))
best = {e: 9e9 for e in exes}
for _ in range(5):
    for e in exes:
        p = subprocess.Popen(["taskset", "-c", cpu, e, "tests/zex/zexdoc.com", "50000000"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _, st, ru = os.wait4(p.pid, 0)
        best[e] = min(best[e], ru.ru_utime + ru.ru_stime)
print("\nZEXDOC, million instructions a second (best of 5 x 50M, CPU %s)" % cpu)
for e in exes:
    print(f"{os.path.basename(e):20} {50 / best[e]:6.1f}")
PY

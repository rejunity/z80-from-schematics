| Emulator | Sees every | ZEXDOC Minstr/s | Z80 clock | Against cfast |
|---|---|---:|---:|---:|
| **rz80 cfast, z80f_run** | half clock | 45.7 | 370 MHz | 1.00× |
| rz80 cfast, z80f_tick | half clock | 11.1 | 90 MHz | 0.24× |
| rz80 C model | half clock | 3.9 | 32 MHz | 0.09× |
| floooh/chips | clock | 29.2 | 236 MHz | 0.64× |
| suzukiplan | instruction | 132.2 | 1069 MHz | 2.89× |
| superzazu | instruction | 231.7 | 1873 MHz | 5.07× |
| redcode | instruction | 239.1 | 1931 MHz | 5.23× |

The first 50,000,000 instructions of ZEXDOC, the best of 5 rounds of each emulator's CPU time (on CPU 3); Z80 clock: the T-states it emulates a second. Intel(R) Core(TM) i7-7700 CPU @ 3.60GHz, gcc (GCC) 16.2.0, -O3, each emulator in the fastest of its 8 builds on this machine (with or without -flto, padded jumps, PIE: below); the project's reference machine, commit 22255eb, 2026-12-26 12:04 UTC.

- **rz80 cfast, z80f_run**: the phase engine generated from the C model's timing tables, steps back to back with the bus inlined (`cfast/`); built -O3 -flto, padded jumps, no PIE
- **rz80 cfast, z80f_tick**: the same steps, one half clock per call, the pins in a word; built -O3, no PIE
- **rz80 C model**: the reference model the RTL is checked against (`cmodel/`); built -O3 -flto, padded jumps
- **floooh/chips**: [floooh/chips](https://github.com/floooh/chips) `z80.h`: `z80_tick`, the pins in a word; built -O3 -flto, padded jumps, no PIE
- **suzukiplan**: [suzukiplan/z80](https://github.com/suzukiplan/z80): `execute(1)`; built -O3 -flto, padded jumps, no PIE
- **superzazu**: [superzazu/z80](https://github.com/superzazu/z80): `z80_step`; built -O3 -flto, padded jumps, no PIE
- **redcode**: [redcode/Z80](https://github.com/redcode/Z80): `z80_execute(1)`; built -O3 -flto, no PIE

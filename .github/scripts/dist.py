#!/usr/bin/env python3
"""dist.py - the downloads and the GitHub Pages site of the Targets runs.

  dist.py fpga <board> <out>   fpga/<board>'s bitstreams after `make ci`,
                               named for download, + rz80-<board>.json
  dist.py asic <pdk> <out>     asic/<pdk>'s latest LibreLane runs, the core
                               and the chip: the GDS, a picture of it, a map
                               of the cells by Z80 block, and a map of the
                               core's cells by kind or of the chip's clock
                               and power (needs gdstk, numpy and Pillow);
                               for a chip simulated at transistor level
                               (asic/spice/chip/<pdk>/), its pins as a logic
                               analyser shows them, and all of that
                               simulation's figures in spice/chip/<pdk>/
                               (other corners' in spice/chip/<pdk>/<corner>/)
                               + rz80-<pdk>.json
  dist.py site <in> <out>      index.html over everything fpga/asic made,
                               and over <in>/spice/: the pads and the NMI
                               catcher at transistor level (spice/pads/,
                               spice/nmi/; targets.yml)
                               and over <in>/circuits/: the tapeout chip's
                               pads on the boards of 8-bit computers
                               (pages.yml takes it from that chip's
                               repository)
  dist.py summary <in> <url>   job-summary markdown: the layout renders as
                               served by the site deployed at <url>

fpga and asic run in the repository root at the end of each job of
fpga-board.yml / asic-pdk.yml (artifacts fpga-<board>-bitstreams and
asic-<pdk>-gds); targets.yml downloads them all into one directory for
site and summary.
"""
import fnmatch
import glob
import html
import importlib.util
import json
import os
import re
import shutil
import struct
import sys
from datetime import datetime, timezone

SERVER = os.environ.get('GITHUB_SERVER_URL', 'https://github.com')
REPO = os.environ.get('GITHUB_REPOSITORY', 'rejunity/z80-from-schematics')
RUN_ID = os.environ.get('GITHUB_RUN_ID', '')
RUN_URL = f'{SERVER}/{REPO}/actions/runs/{RUN_ID}' if RUN_ID else ''

BOARDS = {
    'icepi-zero':      ('IcePi Zero', 'Lattice ECP5 LFE5U-25F'),
    'tang-primer-25k': ('Sipeed Tang Primer 25K', 'Gowin GW5A-LV25MG121NES'),
    'icebreaker':      ('iCEBreaker', 'Lattice iCE40UP5K'),
    'pico-ice':        ('pico-ice', 'Lattice iCE40UP5K + RP2040'),
    'icesugar':        ('iCESugar', 'Lattice iCE40UP5K'),
}
PDKS = {
    'sky130':     'SkyWater SKY130',
    'ihp-sg13g2': 'IHP SG13G2',
    'gf180mcu':   'GlobalFoundries GF180MCU',
    'gf180mcu-9t': 'GlobalFoundries GF180MCU, 9-track cells',
}
# site and summary order: each PDK's core, then the chips with pad rings
ENTRIES = list(PDKS) + [f'{p}-chip' for p in PDKS]
# Layout pictures: each PDK's drawn device and metal layers, bottom to top,
# blended as translucent colours over a dark background, so the cell rows,
# the routing and the power straps all show at die scale. (LibreLane's own
# KLayout render uses the PDK's layer properties, which read badly at this
# scale: sky130's is one magenta block of met2. It stays in the results
# artifact and stands in if render() fails.)
STYLE = {'diff': ((70, 110, 80), .5), 'poly': ((150, 70, 70), .5), 'li': ((150, 130, 100), .45),
         'm1': ((60, 130, 246), .55), 'm2': ((217, 70, 239), .5), 'm3': ((34, 211, 238), .5),
         'm4': ((132, 204, 22), .5), 'm5': ((245, 158, 11), .55),
         'top1': ((253, 224, 71), .55), 'top2': ((249, 115, 22), .55)}
STACKS = {  # (GDS layer, datatype, style) of the drawing layers, bottom to top
    'sky130':     [(65, 20, 'diff'), (66, 20, 'poly'), (67, 20, 'li'), (68, 20, 'm1'), (69, 20, 'm2'),
                   (70, 20, 'm3'), (71, 20, 'm4'), (72, 20, 'm5')],
    'ihp-sg13g2': [(1, 0, 'diff'), (5, 0, 'poly'), (8, 0, 'm1'), (10, 0, 'm2'), (30, 0, 'm3'),
                   (50, 0, 'm4'), (67, 0, 'm5'), (126, 0, 'top1'), (134, 0, 'top2')],
    'gf180mcu':   [(22, 0, 'diff'), (30, 0, 'poly'), (34, 0, 'm1'), (36, 0, 'm2'), (42, 0, 'm3'),
                   (46, 0, 'm4'), (81, 0, 'm5'), (53, 0, 'top1')],
}
STACKS['gf180mcu-9t'] = STACKS['gf180mcu']
BACKGROUND = (13, 17, 23)
# Cell map: every standard-cell instance (a reference in the GDS) as its
# outline, coloured by the kind of library cell. First match wins, on the
# cell name without library prefix and drive strength (sky130 dfrtp_1,
# IHP dfrbpq_1, gf180 dffrnq_1; dlygate / dlyb are delay buffers, not
# latches).
CELL_KINDS = {  # kind: (name pattern, colour), in legend order
    'I/O pads': (r'(gf180mcu_fd_io__|sg13g2_IOPad|sg13g2_Corner|sg13g2_Filler|bondpad)', (148, 163, 184)),
    'flip-flops': (r'(s?df|edf)', (255, 90, 54)),
    'latches': (r'(dl[xrhl]|s?dlclkp|lat|icg|s?lgcp)', (236, 72, 153)),
    'buffers and delays': (r'(buf|inv|clkbuf|clkinv|clkdlybuf|dly)', (20, 184, 166)),
    'logic': (None, (79, 111, 174)),   # everything else
    'fill/decap/tap': (r'(fill|decap|tap|endcap|diode|antenna|tie|conb)', (43, 49, 59)),
}
CELL_LIBRARY_PREFIX = r'^(sky130_fd_sc_\w+?__|sg13g2_|gf180mcu_fd_sc_mcu\w+?__)'
# Block map: every placed instance (final DEF, sizes from the cell LEFs)
# coloured by the RTL block it was synthesized in. Synthesis flattens only
# after mapping (SYNTH_HIERARCHY_MODE deferred_flatten), so instance names
# keep their path: u_core.u_alu._123_. Top-level _N_ cells are z80_top's
# pin logic; other unprefixed names are what place-and-route added.
BLOCKS = {  # block: (instance name pattern, colour), first match wins, in legend order
    'ALU': (r'u_core\.u_alu\.', (239, 68, 68)),
    'register file': (r'u_core\.u_regs\.', (250, 204, 21)),
    'decoder PLA': (r'u_core\.u_pla\.', (168, 85, 247)),
    'execute': (r'u_core\.u_exec\.', (59, 130, 246)),
    'address': (r'u_core\.u_addr\.', (34, 197, 94)),
    'timing': (r'u_core\.u_timing', (34, 211, 238)),
    'core sequencer, state': (r'u_core\.', (244, 114, 182)),
    'pin logic': (r'_\d+_$', (226, 232, 240)),
    'P&R buffers, clock tree': (r'', (90, 110, 120)),
}
PAD_BLOCK = ('I/O pads', (148, 163, 184))
# the pad ring's corners, fillers and bond pads, darker than the pads
RING = (58, 66, 80)
# Clock and power picture of a chip, from its final DEF and its macro's:
# the power nets' rings, stripes and rails (rails faint), the supply pads in
# their net's colour, and on top the clock -- the CLK pad and its bond pad,
# every USE CLOCK wire, every clock buffer -- in green with a dark halo.
CLOCK = (74, 222, 128)
POWER = {  # net: (legend, colour)
    'VDD': ('core supply (VDD)', (248, 113, 113)),
    'VSS': ('ground (VSS)', (96, 165, 250)),
    'IOVDD': ('I/O supply (IOVDD)', (251, 191, 36)),
    'IOVSS': ('I/O ground (IOVSS)', (45, 212, 191)),
}
SUPPLY_PADS = [  # (pad master pattern, its net), first match wins
    (r'gf180mcu_fd_io__dvdd', 'VDD'), (r'gf180mcu_fd_io__dvss', 'VSS'),
    (r'sg13g2_IOPadIOVdd', 'IOVDD'), (r'sg13g2_IOPadIOVss', 'IOVSS'),
    (r'sg13g2_IOPadVdd', 'VDD'), (r'sg13g2_IOPadVss', 'VSS'),
]
SIGNAL_PAD = (100, 112, 130)
# (make ci's build, download name): the sbc build with NASCOM BASIC, the
# same with Tiny BASIC (build_tiny/), the Z80 chip replacement
VARIANTS = (('build/top_sbc', 'basic'), ('build_tiny/top_sbc', 'tinybasic'), ('build/top_chip', 'chip'))
BITSTREAM_EXTS = ('bit', 'bin', 'fs', 'uf2')


def readme_url(kind, name):
    branch = f'fpga-{name}-basic' if kind == 'fpga' else f'asic-{name}'
    return f'{SERVER}/{REPO}/blob/{branch}/{kind}/{name}/README.md'


def fpga(board, out):
    files = []
    for build, variant in VARIANTS:
        for ext in BITSTREAM_EXTS:
            src = os.path.join('fpga', board, f'{build}.{ext}')
            if os.path.isfile(src):
                os.makedirs(out, exist_ok=True)
                files.append(f'rz80-{board}-{variant}.{ext}')
                shutil.copy(src, os.path.join(out, files[-1]))
    if not files:
        return
    name, device = BOARDS.get(board, (board, ''))
    info = {'board': board, 'name': name, 'device': device, 'files': files,
            'built_from': os.environ.get('BUILT_FROM', ''), 'run': RUN_URL}
    json.dump(info, open(os.path.join(out, f'rz80-{board}.json'), 'w'), indent=1)
    w = len(f'rz80-{board}-tinybasic.*  ')
    lines = [f'rz80 for the {name} ({device})',
             f"built from {info['built_from'] or '?'}" + (f', GitHub Actions run {RUN_URL}' if RUN_URL else ''), '',
             f'rz80-{board}-basic.*'.ljust(w) + "BASIC single-board computer: NASCOM BASIC 4.7",
             ' ' * w + "in ROM, console on the board's serial port",
             f'rz80-{board}-tinybasic.*'.ljust(w) + 'the same computer with 1K Tiny BASIC',
             f'rz80-{board}-chip.*'.ljust(w) + "Z80 chip replacement: the board's pins are a",
             ' ' * w + "Z80's bus, CLK comes from outside"]
    if any(f.endswith('.uf2') for f in files):
        lines.append('(.uf2: the same bitstream, for the board\'s USB drive)')
    lines += ['', 'Pins, console settings and how to program the board:', readme_url('fpga', board)]
    open(os.path.join(out, f'rz80-{board}-README.txt'), 'w').write('\n'.join(lines) + '\n')


def render(top, png, stack, width=1200, supersample=3):
    """Draw each layer's polygons (flattened) at supersample x the final
    size, box-filter that down to the layer's coverage per pixel and blend
    its colour in by coverage x opacity; save as a 256-colour PNG."""
    import numpy as np
    from PIL import Image, ImageDraw
    (x0, y0), (x1, y1) = top.bounding_box()
    w, h = width, round(width * (y1 - y0) / (x1 - x0))
    k = w * supersample / (x1 - x0)
    img = np.empty((h, w, 3))
    img[:] = BACKGROUND
    for layer, datatype, style in stack:
        polygons = top.get_polygons(layer=layer, datatype=datatype)
        if not polygons:
            continue
        mask = Image.new('L', (w * supersample, h * supersample), 0)
        draw = ImageDraw.Draw(mask)
        for p in polygons:
            draw.polygon(((p.points - (x0, y1)) * (k, -k)).ravel().tolist(), fill=255)
        rgb, opacity = STYLE[style]
        a = np.asarray(mask.resize((w, h), Image.BOX), float)[..., None] / 255 * opacity
        img = img * (1 - a) + np.array(rgb, float) * a
    Image.fromarray(img.round().astype(np.uint8)).quantize(256).save(png, optimize=True)


def is_pad(master):
    """A signal or supply pad (not a pad-ring corner, filler or bond pad)."""
    return master.startswith(('gf180mcu_fd_io__bi', 'gf180mcu_fd_io__in', 'gf180mcu_fd_io__dv', 'sg13g2_IOPad'))


def cell_kind(name):
    # a chip's GDS renames the cells inside a hard macro with a short tag:
    # UF_<library cell>, Y3_<library cell>, ...
    name = re.sub(r'^\w*?_(?=sky130_fd_sc|sg13g2_|gf180mcu_fd_sc)', '', name)
    if re.match(CELL_KINDS['I/O pads'][0], name):
        return 'I/O pads'
    base = re.sub(r'_\d+$', '', re.sub(CELL_LIBRARY_PREFIX, '', name))
    return next((kind for kind, (pattern, _) in CELL_KINDS.items()
                 if pattern and kind != 'I/O pads' and re.match(pattern, base)), 'logic')


def transform(ref, point):
    """A point of a referenced cell in the referencing cell (gdstk order:
    x reflection, magnification, rotation, then the origin)."""
    import math
    x, y = point
    if ref.x_reflection:
        y = -y
    m = ref.magnification or 1
    c, s = math.cos(ref.rotation or 0), math.sin(ref.rotation or 0)
    return (ref.origin[0] + m * (x * c - y * s), ref.origin[1] + m * (x * s + y * c))


def transform_box(ref):
    """The corners of a reference's bounding box, in the referencing cell."""
    (a, b), (c, d) = ref.bounding_box()
    return [(a, b), (a, d), (c, b), (c, d)]


def render_cells(top, png, width=1200, supersample=3):
    """The cell map; returns the instance count per kind (png None: the
    counts only)."""
    import gdstk
    from PIL import Image, ImageDraw
    (x0, y0), (x1, y1) = top.bounding_box()
    w, h = width, round(width * (y1 - y0) / (x1 - x0))
    k = w * supersample / (x1 - x0)
    im = Image.new('RGB', (w * supersample, h * supersample), BACKGROUND)
    draw = ImageDraw.Draw(im)
    counts = dict.fromkeys(CELL_KINDS, 0)

    def placed(cell, outer=lambda p: p):
        """(library cell name, bounding box) of every standard or pad cell
        instance, through hard macros (a chip's z80_top) -- not into the
        library cells themselves, whose GDS has subcells of its own."""
        for r in cell.references:
            if not isinstance(r.cell, gdstk.Cell):
                continue
            if r.cell.references and not re.match(CELL_LIBRARY_PREFIX, r.cell.name) and cell_kind(r.cell.name) != 'I/O pads':
                yield from placed(r.cell, lambda p, r=r, outer=outer: outer(transform(r, p)))
            else:
                corners = [outer(q) for q in transform_box(r)]
                xs, ys = [q[0] for q in corners], [q[1] for q in corners]
                yield r.cell.name, (min(xs), min(ys), max(xs), max(ys))
    cells = [(cell_kind(name), name, box) for name, box in placed(top)]
    cells.sort(key=lambda c: c[0] != 'fill/decap/tap')   # fillers first: real cells draw over them
    for kind, name, (a, b, c, d) in cells:
        counts[kind] += kind != 'I/O pads' or is_pad(name)
        if png is None:
            continue
        rgb = RING if kind == 'I/O pads' and not is_pad(name) else CELL_KINDS[kind][1]
        draw.rectangle(((a - x0) * k, (y1 - d) * k, (c - x0) * k, (y1 - b) * k),
                       fill=rgb, outline=tuple(int(v * .55) for v in rgb), width=max(1, supersample // 2))
    if png is not None:
        im.resize((w, h), Image.LANCZOS).quantize(256).save(png, optimize=True)
    return counts


def read_def(run):
    """The die box and the placed components (name, master, x, y, orientation)
    of a run's final DEF, in um; None without one."""
    defs = glob.glob(run + 'final/def/*.def')
    if not defs:
        return None
    text = open(defs[0]).read()
    dbu = int(re.search(r'UNITS DISTANCE MICRONS (\d+)', text).group(1))
    die = tuple(int(v) / dbu for v in re.search(
        r'DIEAREA\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)', text).groups())
    components = text[text.index('COMPONENTS'):text.index('END COMPONENTS')]
    placed = [(name.replace('\\', ''), master, int(x) / dbu, int(y) / dbu, orient) for name, master, x, y, orient in
              re.findall(r'-\s+(\S+)\s+(\S+)[^;]*?\+\s*(?:PLACED|FIXED)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*(\w+)', components)]
    return die, placed


def render_blocks(run, png, width=1200, supersample=3, macro_runs=None):
    """The block map; returns the instance count per block, or None when
    the run's instance names carry no hierarchy (flattened before synthesis).
    macro_runs: {macro master: its run}, whose DEF supplies the macro's
    cells (placed unrotated, as the chip's z80_top is)."""
    from PIL import Image, ImageDraw
    cfg = json.load(open(run + 'resolved.json'))
    if not (got := read_def(run)):
        return None
    (x0, y0, x1, y1), placed = got
    for comp in [c for c in placed if c[1] in (macro_runs or {})]:
        name, master, mx, my, orient = comp
        if (inner := read_def(macro_runs[master])) and orient == 'N':
            placed.remove(comp)
            placed += [(n, m, mx + x, my + y, o) for n, m, x, y, o in inner[1]]
    if not any(re.match(r'(u_top\.)?u_core\.', name) for name, *_ in placed):
        return None
    sizes = {}
    for lef in (cfg.get('CELL_LEFS') or []) + (cfg.get('PAD_LEFS') or []) + (cfg.get('EXTRA_LEFS') or []):
        for macro, body in re.findall(r'MACRO\s+(\S+)(.*?)END\s+\1\b', open(lef).read(), re.S):
            if size := re.search(r'SIZE\s+([\d.]+)\s+BY\s+([\d.]+)', body):
                sizes[macro] = (float(size.group(1)), float(size.group(2)))
    w, h = width, round(width * (y1 - y0) / (x1 - x0))
    k = w * supersample / (x1 - x0)
    im = Image.new('RGB', (w * supersample, h * supersample), BACKGROUND)
    draw = ImageDraw.Draw(im)
    counts = {block: 0 for block in BLOCKS}
    if cfg.get('PAD_LEFS'):
        counts = {PAD_BLOCK[0]: 0, **counts}
    fill = CELL_KINDS['fill/decap/tap']
    cells = []
    for name, master, x, y, orient in placed:
        if master not in sizes:
            continue
        if cell_kind(master) == 'I/O pads':
            counts[PAD_BLOCK[0]] += is_pad(master)
            cells.append((PAD_BLOCK[0], PAD_BLOCK[1] if is_pad(master) else RING, master, x, y, orient))
            continue
        if cell_kind(master) == 'fill/decap/tap' or name.startswith(('FILLER', 'TAP_', 'PHY_EDGE')):
            cells.append((None, fill[1], master, x, y, orient))
            continue
        name = re.sub(r'^u_top\.', '', name)   # the chip's z80_top instance
        block = next(b for b, (pattern, _) in BLOCKS.items() if re.match(pattern, name) or not pattern)
        counts[block] += 1
        cells.append((block, BLOCKS[block][1], master, x, y, orient))
    cells.sort(key=lambda c: c[0] is not None)   # fillers first: real cells draw over them
    for block, rgb, master, x, y, orient in cells:
        cw, ch = sizes[master]
        if orient in ('E', 'W', 'FE', 'FW'):
            cw, ch = ch, cw
        draw.rectangle(((x - x0) * k, (y1 - y - ch) * k, (x + cw - x0) * k, (y1 - y) * k),
                       fill=rgb, outline=tuple(int(v * .55) for v in rgb), width=max(1, supersample // 2))
    im.resize((w, h), Image.LANCZOS).quantize(256).save(png, optimize=True)
    return counts



def def_routes(text, section, keep):
    """The routed shapes of the nets in a DEF section ('NETS', 'SPECIALNETS')
    that keep(name, statement) accepts, in DEF units: (net, shape, width,
    (x1, y1, x2, y2), kind) -- kind 'path' for a centreline segment (width
    the special wire's, None for a regular net's), 'rect' for a rectangle."""
    start = text.find('\n' + section + ' ')
    if start < 0:
        return []
    out = []
    for stmt in text[start:text.find('\nEND ' + section, start)].split(';'):
        m = re.match(r'\s*-\s+(\S+)', stmt)
        if not m or not keep(m.group(1), stmt):
            continue
        net = m.group(1)
        for a, b, c, d in re.findall(r'\+\s*RECT\s+\S+\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)\s*\(\s*(-?\d+)\s+(-?\d+)\s*\)', stmt):
            out.append((net, 'RECT', None, (int(a), int(b), int(c), int(d)), 'rect'))
        for seg in re.split(r'\b(?:ROUTED|FIXED|COVER|SHIELD|NEW)\b', stmt)[1:]:
            toks = seg.split()
            if not toks:
                continue
            width = int(toks[1]) if len(toks) > 1 and toks[1].isdigit() else None
            shape = (re.search(r'\+\s*SHAPE\s+(\w+)', seg) or [None, None])[1]
            pts, last = [], None
            for item in re.finditer(r'(RECT\s*)?\(\s*([^)]*)\)', seg):
                vals = item.group(2).split()
                if item.group(1):          # RECT ( dx1 dy1 dx2 dy2 ) at the last point
                    if last and len(vals) == 4:
                        dx1, dy1, dx2, dy2 = map(int, vals)
                        out.append((net, shape, None, (last[0] + dx1, last[1] + dy1, last[0] + dx2, last[1] + dy2), 'rect'))
                    continue
                if len(vals) < 2:
                    continue
                last = (last[0] if vals[0] == '*' else int(vals[0]), last[1] if vals[1] == '*' else int(vals[1]))
                pts.append(last)
            out += [(net, shape, width, (p[0], p[1], q[0], q[1]), 'path') for p, q in zip(pts, pts[1:])]
    return out


def render_power_clock(run, png, macro_runs, width=1200, supersample=3):
    """A chip's clock and power distribution (see CLOCK / POWER); returns
    the legend entries drawn: {label: (colour, count)}."""
    import numpy as np
    from PIL import Image, ImageDraw
    cfg = json.load(open(run + 'resolved.json'))
    if not (got := read_def(run)):
        return None
    (x0, y0, x1, y1), placed = got
    sizes = {}
    lefs = (cfg.get('CELL_LEFS') or []) + (cfg.get('PAD_LEFS') or []) + (cfg.get('EXTRA_LEFS') or [])
    lefs += [f for m in (cfg.get('MACROS') or {}).values() for f in (m.get('lef') or [])]
    for lef in lefs:
        for macro, body in re.findall(r'MACRO\s+(\S+)(.*?)END\s+\1\b', open(lef).read(), re.S):
            if size := re.search(r'SIZE\s+([\d.]+)\s+BY\s+([\d.]+)', body):
                sizes[macro] = (float(size.group(1)), float(size.group(2)))
    w, h = width, round(width * (y1 - y0) / (x1 - x0))
    k = w * supersample / (x1 - x0)
    W, H = w * supersample, h * supersample
    px = lambda x, y: ((x - x0) * k, (y1 - y) * k)
    img = np.empty((h, w, 3))
    img[:] = BACKGROUND

    def layer(draw_fn, rgb, opacity):
        nonlocal img
        mask = Image.new('L', (W, H), 0)
        draw_fn(ImageDraw.Draw(mask))
        a = np.asarray(mask.resize((w, h), Image.BOX), float)[..., None] / 255 * opacity
        img = img * (1 - a) + np.array(rgb, float) * a

    def box(name, master, x, y, orient):
        cw, ch = sizes[master]
        if orient in ('E', 'W', 'FE', 'FW'):
            cw, ch = ch, cw
        return x, y, x + cw, y + ch

    # the macro's own cells and wiring, moved to where the chip placed it
    dbu = lambda t: int(re.search(r'UNITS DISTANCE MICRONS (\d+)', t).group(1))
    text = open(glob.glob(run + 'final/def/*.def')[0]).read()
    sources = [(text, dbu(text), 0.0, 0.0)]
    macro_boxes = []
    for name, master, mx, my, orient in placed:
        if master in (macro_runs or {}) and master in sizes:
            macro_boxes.append(box(name, master, mx, my, orient))
            if orient == 'N' and (defs := glob.glob(macro_runs[master] + 'final/def/*.def')):
                inner = open(defs[0]).read()
                sources.append((inner, dbu(inner), mx, my))
                placed = placed + [(n, m, mx + x, my + y, o) for n, m, x, y, o in read_def(macro_runs[master])[1]]

    # pads: signal grey, supply in its net's colour, CLK green; the ring's
    # corners and fillers dark; IHP's bond pads (IO_BOND_<pad>) as their pad
    masters = {name: master for name, master, *_ in placed}
    def pad_colour(name, master):
        if name.startswith('IO_BOND_'):
            pad = name[len('IO_BOND_'):]
            return pad_colour(pad, masters.get(pad, ''))
        if re.search(r'(^|_)CLK$', name):
            return CLOCK
        net = next((n for pat, n in SUPPLY_PADS if re.match(pat, master)), None)
        if net:
            return POWER[net][1]
        return SIGNAL_PAD if is_pad(master) or master.startswith('bondpad') else RING
    pads = [(pad_colour(n, m), m, box(n, m, x, y, o)) for n, m, x, y, o in placed
            if m in sizes and (cell_kind(m) == 'I/O pads' or m.startswith('bondpad'))]
    pad_count = lambda rgb: sum(1 for c, m, _ in pads if c == rgb and is_pad(m))
    for rgb in {c for c, *_ in pads}:
        def draw(d, rgb=rgb):
            for c, _, (a, b, cc, dd) in pads:
                if c == rgb:
                    d.rectangle((*px(a, dd), *px(cc, b)), fill=255)
        layer(draw, rgb, .85)
    def outline(d):
        for a, b, c, dd in macro_boxes:
            d.rectangle((*px(a, dd), *px(c, b)), outline=255, width=supersample * 2)
    layer(outline, (148, 163, 184), .6)

    # power: every power net's special wiring (no fill); the cell rows'
    # rails faint, rings and stripes solid
    def is_power(name, stmt):
        return name in POWER
    for net in POWER:
        segs = []
        for t, u, ox, oy in sources:
            segs += [(shape, wd, kind, (ax / u + ox, ay / u + oy, bx / u + ox, by / u + oy), wd and wd / u)
                     for n, shape, wd, (ax, ay, bx, by), kind in def_routes(t, 'SPECIALNETS', lambda n, s: n == net)
                     if shape != 'DRCFILL']
        if not segs:
            continue
        def shapes(d, rails):
            for shape, wd, kind, (ax, ay, bx, by), wum in segs:
                if (shape == 'FOLLOWPIN') != rails:
                    continue
                if kind == 'rect':
                    d.rectangle((*px(min(ax, bx), max(ay, by)), *px(max(ax, bx), min(ay, by))), fill=255)
                else:
                    half = (wum or 0) / 2
                    d.rectangle((*px(min(ax, bx) - half, max(ay, by) + half),
                                 *px(max(ax, bx) + half, min(ay, by) - half)), fill=255)
        layer(lambda d: shapes(d, True), POWER[net][1], .3)
        layer(lambda d: shapes(d, False), POWER[net][1], .8)

    # clock: every USE CLOCK wire, chip and macro, and the clock buffers, on
    # top: a dark halo, then green; never thinner than 3 px
    wires = []
    for t, u, ox, oy in sources:
        wires += [((ax / u + ox, ay / u + oy), (bx / u + ox, by / u + oy))
                  for n, shape, wd, (ax, ay, bx, by), kind in def_routes(t, 'NETS', lambda n, s: '+ USE CLOCK' in s)
                  if kind == 'path']
    bufs = [box(n, m, x, y, o) for n, m, x, y, o in placed
            if m in sizes and re.match(r'(clkbuf|clkload|clkinv)', n.split('.')[-1])]
    def clock(d, grow):
        lw = (3 + 2 * grow) * supersample
        for p, q in wires:
            d.line((*px(*p), *px(*q)), fill=255, width=lw)
        for a, b, c, dd in bufs:
            (ax, ay), (bx, by) = px(a, dd), px(c, b)
            g = max(0, (3 * supersample - (bx - ax)) / 2) + grow * supersample
            d.rectangle((ax - g, ay - g, bx + g, by + g), fill=255)
    layer(lambda d: clock(d, 2), BACKGROUND, .9)
    layer(lambda d: clock(d, 0), CLOCK, 1.0)
    # legend: the clock buffers; the pads of each supply net and the signals
    counts = {'clock: CLK pad, wires, buffers': (CLOCK, len(bufs))}
    counts.update({label: (rgb, pad_count(rgb)) for label, rgb in POWER.values() if pad_count(rgb)})
    counts['signal pads'] = (SIGNAL_PAD, pad_count(SIGNAL_PAD))
    Image.fromarray(img.round().astype(np.uint8)).quantize(256).save(png, optimize=True)
    return counts


def collect(run, key, name, stack, out, extra=None, macro_runs=None):
    """One LibreLane run: rz80-<key>.gds, its pictures and rz80-<key>.json;
    macro_runs as for render_blocks."""
    cfg = json.load(open(run + 'resolved.json'))
    m = json.load(open(run + 'final/metrics.json'))
    design = cfg['DESIGN_NAME']
    os.makedirs(out, exist_ok=True)
    files, cells, blocks, power = [], None, None, None
    gds = run + f'final/gds/{design}.gds'
    if os.path.isfile(gds):
        shutil.copy(gds, os.path.join(out, f'rz80-{key}.gds'))
        files.append(f'rz80-{key}.gds')
        png = os.path.join(out, f'rz80-{key}.png')
        try:
            import gdstk
            top = gdstk.read_gds(gds).top_level()[0]
            render(top, png, stack)
            files.append(f'rz80-{key}.png')
            if macro_runs:   # a chip: its clock and power, not a cell map
                cells = render_cells(top, None)
                power = render_power_clock(run, os.path.join(out, f'rz80-{key}-power.png'), macro_runs)
                if power:
                    files.append(f'rz80-{key}-power.png')
            else:
                cells = render_cells(top, os.path.join(out, f'rz80-{key}-cells.png'))
                files.append(f'rz80-{key}-cells.png')
            blocks = render_blocks(run, os.path.join(out, f'rz80-{key}-blocks.png'), macro_runs=macro_runs)
            if blocks:
                files.append(f'rz80-{key}-blocks.png')
        except Exception as e:
            print(f"::warning::dist.py: no pictures of {key} ({e!r}), LibreLane's render instead")
            if os.path.isfile(run + f'final/render/{design}.png') and not os.path.isfile(png):
                shutil.copy(run + f'final/render/{design}.png', png)
                files.append(f'rz80-{key}.png')
    x0, y0, x1, y1 = (float(v) for v in m['design__die__bbox'].split())
    # worst setup slack over the corners the flow signs off (summary.py's rule)
    gate = cfg.get('TIMING_VIOLATION_CORNERS') or ['*tt*']
    ws = [v for k, v in m.items() if k.startswith('timing__setup__ws__corner:')
          and any(fnmatch.fnmatch(k.split('corner:')[1], g) for g in gate)]
    info = {'pdk': key, 'name': name, 'pdk_variant': cfg.get('PDK'),
            'library': cfg.get('STD_CELL_LIBRARY'), 'design': design, 'files': files,
            'die_um': [round(x1 - x0, 1), round(y1 - y0, 1)],
            'std_cells': m.get('design__instance__count__stdcell'),
            'utilisation': m.get('design__instance__utilization'),
            'clock_period_ns': cfg.get('CLOCK_PERIOD'),
            'signoff_corners': gate, 'setup_ws_ns': min(ws) if ws else None,
            'cells': cells, 'blocks': blocks, 'power': power, 'built_from': os.environ.get('BUILT_FROM', ''), 'run': RUN_URL,
            **(extra or {})}
    json.dump(info, open(os.path.join(out, f'rz80-{key}.json'), 'w'), indent=1)


def latest(pattern):
    runs = sorted(glob.glob(pattern), key=os.path.getmtime)
    return runs[-1] if runs and os.path.isfile(runs[-1] + 'final/metrics.json') else None


def asic(pdk, out):
    readme = readme_url('asic', pdk)
    core = latest(os.path.join('asic', pdk, 'runs', '*', ''))
    if core:
        collect(core, pdk, PDKS.get(pdk, pdk), STACKS[pdk], out, {'readme': readme})
    # the chip: z80_top, hardened by that run, in its pad ring (asic/<pdk>/chip/, `make chip`)
    if run := latest(os.path.join('asic', pdk, 'chip', 'runs', '*', '')):
        cfg = json.load(open(run + 'resolved.json'))
        pads = sum(len(cfg.get(side) or []) for side in ('PAD_SOUTH', 'PAD_EAST', 'PAD_NORTH', 'PAD_WEST'))
        collect(run, f'{pdk}-chip', f'{PDKS.get(pdk, pdk)} chip, {pads} pads', STACKS[pdk], out,
                {'readme': readme, 'pads': pads}, macro_runs={'z80_top': core} if core else None)
        # its pins, as asic/spice/chip.py simulated them at transistor level (committed: hours of ngspice)
        pins = os.path.join('asic', 'spice', 'chip', pdk, 'program-dark.svg')
        if os.path.isfile(pins):
            shutil.copy(pins, os.path.join(out, f'rz80-{pdk}-chip-pins.svg'))
            info = json.load(open(os.path.join(out, f'rz80-{pdk}-chip.json')))
            info['files'].append(f'rz80-{pdk}-chip-pins.svg')
            json.dump(info, open(os.path.join(out, f'rz80-{pdk}-chip.json'), 'w'), indent=1)
            # and all of that run's figures, for the site's transistor-level section
            res = os.path.join(os.path.dirname(pins), 'results.json')
            if os.path.isfile(res):
                dst = os.path.join(out, 'spice', 'chip', pdk)
                os.makedirs(dst, exist_ok=True)
                for f in json.load(open(res))['figures'] + ['results.json']:
                    shutil.copy(os.path.join(os.path.dirname(pins), f), dst)
                # the other corners' runs, committed in <corner>/ beside it
                for cres in sorted(glob.glob(os.path.join(os.path.dirname(pins), '*', 'results.json'))):
                    cdst = os.path.join(dst, os.path.basename(os.path.dirname(cres)))
                    os.makedirs(cdst, exist_ok=True)
                    for f in json.load(open(cres))['figures'] + ['results.json']:
                        shutil.copy(os.path.join(os.path.dirname(cres), f), cdst)


def load(src):
    """The rz80-<board>.json and rz80-<pdk>.json in src, in BOARDS / PDKS order."""
    infos = [json.load(open(p)) for p in glob.glob(os.path.join(src, 'rz80-*.json'))]
    def order(table, key):
        known = [i for i in infos if i.get(key) in table]
        return sorted(known, key=lambda i: list(table).index(i[key]))
    return order(BOARDS, 'board'), order(dict.fromkeys(ENTRIES), 'pdk')


def size(path):
    n = os.path.getsize(path)
    return f'{n / 1e6:.1f} MB' if n >= 1e6 else f'{n / 1e3:.0f} KB'


def asic_facts(p):
    w, h = p['die_um']
    facts = [('Die', f'{w:,.0f} × {h:,.0f} µm ({w * h / 1e6:.2f} mm²)')]
    if p.get('pads'):
        facts.append(('Pads', f"{p['pads']}, each on the side of the Z80's own"))
    if p.get('std_cells') is not None and not p.get('pads'):   # a chip's are its pad glue only
        u = p.get('utilisation')
        facts.append(('Std cells', f"{p['std_cells']:,}" + (f' ({u * 100:.0f} % utilisation)' if u else '')))
    if p.get('clock_period_ns'):
        clk = f"{1000 / float(p['clock_period_ns']):g} MHz"
        if p.get('setup_ws_ns') is not None:
            clk += f", setup slack {p['setup_ws_ns']:+.2f} ns (typical)"
        facts.append(('Clock', clk))
    return facts


PAD_SETS = {  # spice/pads/<pdk>/ (spice-pads.yml): (name, its pads)
    'gf180mcu': ('GF180', "gf180mcu_fd_io's 5 V pads"),
    'ihp-sg13g2': ('IHP SG13G2', "sg13g2_io's 3.3 V pads"),
}
CHIP_CORNERS = ('tt', 'ss', 'ff')
# the corner switch over the transistor-level figures, in its order (chip.py's and nmi.py's corners)
SWITCH_CORNERS = (('ss', 'Slow', '4.5 V, 125 °C'), ('tt', 'Typical', '5.0 V, 25 °C'),
                  ('ff', 'Fast', '5.5 V, −40 °C'))
CHIP_FIGURES = (('fetch', 'opcode fetch (M1)'), ('mread', 'memory read'), ('mwrite', 'memory write'),
                ('iowrite', 'I/O write'), ('ioread', 'I/O read'))


CODE_SPICE = f'{SERVER}/{REPO}/blob/main/asic/spice'


def img_wh(path):
    """' width="W" height="H"' of an SVG or PNG file, '' when unknown: the page keeps each figure's place
    while the images load lazily, so a link to a section lands on it"""
    try:
        if path.endswith('.svg'):
            tag = re.search(r'<svg\b[^>]*>', open(path, 'rb').read(4096).decode('utf-8', 'replace'))
            tag = tag.group(0) if tag else ''
            w = re.search(r'\swidth=["\']([\d.]+)(?:px)?["\']', tag)
            h = re.search(r'\sheight=["\']([\d.]+)(?:px)?["\']', tag)
            vb = re.search(r'\sviewBox=["\'][-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)', tag)
            wh = (w.group(1), h.group(1)) if w and h else vb.groups() if vb else None
        else:
            b = open(path, 'rb').read(24)
            wh = struct.unpack('>II', b[16:24]) if b[:8] == b'\x89PNG\r\n\x1a\n' else None
    except OSError:
        wh = None
    return f' width="{round(float(wh[0]))}" height="{round(float(wh[1]))}"' if wh else ''


# svgplot's figures are drawn on white with their colours as attributes. Shown as images they cannot take the
# page's colours, so theme_svgs() gives each a style sheet for dark mode (a rule beats an attribute): the page's
# dark surface and inks, and for the series the dark steps of the same hues that the interactive plots use.
SVG_DARK = {
    'fill': {'white': '#1d1d1c', '#111': '#ebeae6', '#444': '#b4b3ad', '#555': '#b4b3ad', '#666': '#a2a19b',
             '#777': '#a2a19b', '#888': '#a2a19b', '#c0392b': '#eb6263', '#9a7b12': '#d28e05', '#2b7a2b': '#0aac23',
             '#e3f2e1': '#1d3320'},
    'stroke': {'#111': '#ebeae6', '#555': '#a2a19b', '#666': '#a2a19b', '#777': '#a2a19b', '#888': '#a2a19b',
               '#999': '#8a8983', '#bbb': '#5a5954',
               '#e6e6e6': '#34332f', '#ececec': '#34332f', '#e4e4e4': '#34332f', '#d4d4d4': '#3d3c38', '#f2f2f2': '#2a2a28',
               '#d6dbe1': '#34332f', '#a5b1c2': '#6b7380', '#e3b341': '#d28e05',
               '#1f6fb4': '#338ced', '#1f4f9a': '#7aa7f5', '#9db4dc': '#56719f', '#2b9a3e': '#0aac23',
               '#d1352b': '#eb6263', '#c0392b': '#eb6263', '#8b56b8': '#9887ef', '#d35400': '#e76624',
               '#e07b10': '#e76624', '#c9a227': '#d28e05', '#0f766e': '#00a888', '#7a5a48': '#b08a72'},
}


def theme_svgs(root):
    """Every figure of svgplot's under root (an svg on a white rectangle) gets SVG_DARK as a style sheet for
    dark mode, which is what it shows when opened by itself. Browsers do not agree on prefers-color-scheme
    inside an image (WebKit does not answer it, Chromium answers with the embedding element's color-scheme),
    so each also gets a twin, <name>.dark.svg, with the same rules unconditional, and the page chooses
    between the two itself (dark_pictures). Returns the themed files, relative to root."""
    series = {**SVG_DARK['stroke'], **SVG_DARK['fill']}
    rules = ('text{fill:#ebeae6}' + ''.join(f"[{a}='{k}']{{{a}:{v}}}" for a in ('fill', 'stroke')
                                           for k, v in (series if a == 'fill' else SVG_DARK['stroke']).items()))
    css = f'<style>@media (prefers-color-scheme: dark){{{rules}}}</style>'
    themed = set()
    for folder, _, files in os.walk(root):
        for f in files:
            path = os.path.join(folder, f)
            if not f.endswith('.svg') or f.endswith(('.circuit.svg', '.dark.svg')):
                continue
            text = open(path).read().replace(css, '')          # (a build over an earlier one's files)
            if "fill='white'" not in text[:400] or 'prefers-color-scheme' in text:
                continue
            at = text.index('>') + 1
            open(path, 'w').write(text[:at] + css + text[at:])
            open(path[:-4] + '.dark.svg', 'w').write(f'{text[:at]}<style>{rules}</style>{text[at:]}')
            themed.add(os.path.relpath(path, root).replace(os.sep, '/'))
    return themed


def dark_pictures(page, root, themed):
    """In the page (a file under root) every image of a themed figure becomes a <picture> that takes the
    figure's dark twin in dark mode: the page's own media query, which every browser answers. SWITCH_JS
    keeps the twin in step when it changes an image."""
    if not os.path.isfile(page):
        return
    here = os.path.dirname(page)

    def wrap(m):
        src = m.group(1)
        if os.path.relpath(os.path.normpath(os.path.join(here, src)), root).replace(os.sep, '/') not in themed:
            return m.group(0)
        return (f'<picture><source media="(prefers-color-scheme: dark)" srcset="{src[:-4]}.dark.svg">'
                f'{m.group(0)}</picture>')
    text = open(page).read()
    open(page, 'w').write(re.sub(r'<img\b[^>]*?\ssrc="([^"?#]+\.svg)"[^>]*>', wrap, text))


def spice_helpers(base):
    """there / fig / grid / links / wh over a page's spice/ directory (base), linked as spice/..."""
    e = html.escape
    there = lambda p: os.path.isfile(os.path.join(base, p))
    wh = lambda p: img_wh(os.path.join(base, p))

    def fig(path, caption, wide=False):
        if not there(path):
            return ''
        cls = ' class="wide"' if wide else ''
        return (f'<figure{cls}><a href="spice/{path}"><img src="spice/{path}"{wh(path)} alt="{e(caption)}" '
                f'loading="lazy"></a><figcaption>{caption}</figcaption></figure>')

    def grid(*figs, two=False):   # one figure a row, at a readable size; two for thumbnails
        figs = [f for f in figs if f]
        return f'<div class="figs{" two" if two else ""}">{"".join(figs)}</div>' if figs else ''

    def links(items):
        return ' · '.join(f'<a href="spice/{p}">{label}</a>' for p, label in items if there(p))
    return there, fig, grid, links, wh


def sw_figure(there, caption, wide, ps, have, default, wh=lambda p: '', zones=''):
    """One figure of a corner switch: its image holds each corner's figure (data-<corner>, spice/...).
    zones: areas over the image (a .tabover's)"""
    ok = {c: p for c, p in ps.items() if c in have and there(p)}
    if not ok:
        return ''
    first = ok.get(default) or next(iter(ok.values()))
    data = ''.join(f' data-{c}="spice/{p}"' for c, p in ok.items())
    attrs = (' class="wide"' if wide else '') + ('' if default in ok else ' hidden')
    img = (f'<a href="spice/{first}"><img class="sw" src="spice/{first}"{wh(first)}{data} '
           f'alt="{html.escape(caption)}" loading="lazy"></a>')
    if zones:
        img = f'<div class="over">{img}{zones}</div>'
    return f'<figure{attrs}>{img}<figcaption>{caption}, <span class="cname">{default}</span></figcaption></figure>'


def sw_bar(have, default):
    """The switch itself: slow, typical, fast"""
    buttons = []
    for c, name, cond in SWITCH_CORNERS:
        if c in have:
            on = c == default
            buttons.append(f'<button type="button" role="radio" data-corner="{c}" aria-checked="{"true" if on else "false"}"'
                           f'{"" if on else " tabindex=-1"}>{name}<span class="cv">{c} · {cond}</span></button>')
    return f'<div class="cornersw" role="radiogroup" aria-label="Corner">{"".join(buttons)}</div>'


def switched(there, slots, default='tt', wh=lambda p: ''):
    """Figures that change corner in place: a switch (slow, typical, fast) over a grid whose every image
    holds each corner's figure; SWITCH_JS swaps them, every switch on the page together.
    slots: [(caption, wide, {corner: path under spice/})]. One corner: no switch."""
    have = [c for c, *_ in SWITCH_CORNERS if any(there(ps.get(c, '')) for _, _, ps in slots)]
    if not have:
        return ''
    default = default if default in have else have[0]
    figs = [f for f in (sw_figure(there, caption, wide, ps, have, default, wh) for caption, wide, ps in slots) if f]
    grid = f'<div class="figs">{"".join(figs)}</div>'
    if len(have) < 2:
        return grid
    return f'<div class="cornerset">{sw_bar(have, default)}{grid}</div>'


def zones(svg, names):
    """Where a timeline figure (nmi.py's) has each of its cases: the letters over its plot, as areas across
    the figure for a .tabover -- [(name, left %, width %)], each from midway to its neighbours"""
    try:
        t = open(svg).read()
        w = float(re.search(r"viewBox='0 0 ([\d.]+) ", t).group(1))
        at = {k: float(x) for x, k in re.findall(r"<text x='([\d.]+)' y='[\d.]+'[^>]*>([A-Z])</text>", t) if k in names}
    except (OSError, AttributeError, ValueError):
        return []
    xs = [at[k] for k in names if k in at]
    if len(xs) != len(names) or len(xs) < 2 or xs != sorted(xs):
        return []
    edge = [max(0.0, xs[0] - (xs[1] - xs[0]) / 2)] + [(a + b) / 2 for a, b in zip(xs, xs[1:])] + [w]
    return [(k, 100 * edge[i] / w, 100 * (edge[i + 1] - edge[i]) / w) for i, k in enumerate(names)]


def slug(text):
    return re.sub(r'[^a-z0-9]+', '-', text.lower()).strip('-')


def tabbar(tabs, label, on, cls=''):
    """A row of tab buttons (TABS_JS): [(name, inner html, attributes)]"""
    return (f'<div class="tabsw{" " + cls if cls else ""}" role="tablist" aria-label="{html.escape(label)}">'
            + ''.join(f'<button type="button" role="tab" data-tab="{html.escape(n)}" aria-selected="{"true" if n == on else "false"}"'
                      f'{"" if n == on else " tabindex=-1"}{" " + a if a else ""}>{inner}</button>' for n, inner, a in tabs)
            + '</div>')


def whole_chip(base, pdk, how='hours, so run now and then and committed'):
    """A chip's runs at transistor level (chip.py's results.json and figures, in base/chip/<pdk>/: tt's,
    the other corners' in <corner>/): its pins against the RTL and the AC parameters at every corner, and
    the figures, under a switch between the corners. how: where the runs come from."""
    e = html.escape
    there, fig, grid, links, wh = spice_helpers(base)
    code = CODE_SPICE
    ns = lambda x: '–' if x is None else f'{x:.1f} ns'
    d = f'chip/{pdk}'
    if not there(f'{d}/results.json'):
        return ''
    # tt's run in chip/<pdk>/, the other corners' in chip/<pdk>/<corner>/
    runs = [(json.load(open(os.path.join(base, d, 'results.json'))), d)]
    runs += [(json.load(open(p)), f'{d}/{os.path.basename(os.path.dirname(p))}')
             for p in sorted(glob.glob(os.path.join(base, d, '*', 'results.json')))]
    runs.sort(key=lambda r: CHIP_CORNERS.index(r[0].get('corner')) if r[0].get('corner') in CHIP_CORNERS else 9)
    res = runs[0][0]

    def mismatches(r):
        mism = r.get('functional_mismatches') or []
        if not mism:  # [clock edge (ns), pin, the RTL's value(, the transistors')]
            return '0'
        more = ', ...' if len(mism) > 6 else ''
        return f"<strong>{len(mism)}</strong> ({', '.join(f'{m[1]} at {float(m[0]):.0f} ns' for m in mism[:6])}{more})"

    def spice(r):   # the range over every cycle, and edges the RTL makes that the pins did not
        miss = len(r.get('missing_at_ns') or [])
        rng = (f"{r['spice_min']:.1f} – {r['spice_max']:.1f} ns <span class=\"muted\">({r['n']})</span>"
               if r['n'] else '–')
        return rng + (f" <strong>+ {miss} missing</strong>" if miss else '')

    def margin(r):  # the parameter closest to its limit, over every cycle
        ps = [p for p in r.get('parameters') or [] if p['n']]
        if not ps:
            return '–'
        gap = lambda p: p['limit'] - p['spice_max'] if p['bound'] == 'max' else p['spice_min'] - p['limit']
        p = min(ps, key=gap)
        return f"{gap(p):.1f} ns <span class=\"muted\">{e(p['symbol'])}</span>"

    rows = []
    for r, rd in runs:
        ps = r.get('parameters') or []
        figs = links([(f'{rd}/program.svg', 'program')] + [(f'{rd}/{k}.svg', label) for k, label in CHIP_FIGURES])
        rows.append(f"<tr data-col=\"{e(r.get('corner', ''))}\"><td class=\"nw\"><strong>{e(r.get('corner', ''))}</strong></td><td>{mismatches(r)}</td>"
                    f"<td>{sum(p['pass'] for p in ps)} of {len(ps)}</td><td>{margin(r)}</td><td>{figs}</td></tr>")
    # every parameter at every corner, in the first run's order
    by = [{p['id']: p for p in r.get('parameters') or []} for r, _ in runs]

    def cell(p):
        if not p:
            return '–'
        s = spice(p) + (f" <span class=\"muted\">STA {p['sta']:.1f}</span>" if p.get('sta') is not None else '')
        return s if p['pass'] else f'{s} <strong>fails</strong>'
    params = res.get('parameters') or []
    met = sum(all(c.get(p['id'], {}).get('pass', True) for c in by) for p in params)
    heads = ''.join(f"<th data-col=\"{e(r.get('corner', ''))}\">{e(r.get('corner', ''))}: SPICE (cycles)</th>"
                    for r, _ in runs)
    cs = [e(r.get('corner', '')) for r, _ in runs]

    def prow(p):
        cells = ''.join(f'<td data-col="{c}">{cell(b.get(p["id"]))}</td>' for c, b in zip(cs, by))
        return (f"<tr><td>{p['id']}</td><td>{e(p['symbol'])}</td><td>{'≤' if p['bound'] == 'max' else '≥'} "
                f"{p['limit']:g} ns</td>{cells}</tr>")
    trs = ''.join(prow(p) for p in params)
    table = (f"""<details><summary>The datasheet's AC parameters: {met} of {len(params)} met at every corner,
over every cycle that has them</summary><div class="scroll"><table>
<thead><tr><th>#</th><th>Parameter</th><th>Limit</th>{heads}</tr></thead>
<tbody>{trs}</tbody></table></div></details>""" if params else '')

    # the whole run, then each cycle as the manual draws it; every corner's, switched in place
    g = switched(there, [(caption, k == 'program', {r.get('corner'): f'{rd}/{k}.svg' for r, rd in runs})
                         for k, caption in [('program', 'power-up, RESET, and the program at 4 MHz')] + list(CHIP_FIGURES)],
                 wh=wh)
    shown = ("each corner's: the switch over them changes the corner in place, the dimensions too"
             if len(runs) > 1 else f"{e(res.get('corner', ''))}'s")
    name = PDKS.get(pdk, pdk)
    corners = ', '.join(e(r.get('corner', '')) for r, _ in runs)
    return (f"""<h3 class="sec">The whole chip, {e(name)}</h3>
<p class="muted">The chip's layout extracted with Magic to its transistors and their wiring, and run in
ngspice at each corner ({corners}): power-up, RESET, and a short program
-- a memory read, a memory write, an I/O write and read -- at 4 MHz with 15 ns edges, its outputs into
100 pF (<a href="{code}/chip.py">chip.py</a>; {how}). Its pins are
checked against the RTL at every clock edge after RESET, and the cycles measured as the Z80 manual
draws them; the figures below are {shown}.</p>
<div class="scroll"><table>
<thead><tr><th>Corner</th><th>Pins against the RTL: mismatches</th><th>AC parameters met</th>
<th>Closest to its limit</th><th>Figures</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table></div>
{table}
{g}""")


def transistor(src, out):
    """The site's transistor-level section, over <src>/spice/ (copied to <out>/spice/): the whole chip
    (asic/spice/chip.py's committed run, as asic() copies it), the GF180 chip's NMI catcher
    (asic/spice/nmi.py, in its ASIC job) and the pads (spice-pads.yml's asic/spice/pads.py)."""
    if not os.path.isdir(os.path.join(src, 'spice')):
        return ''
    base = os.path.join(out, 'spice')
    shutil.copytree(os.path.join(src, 'spice'), base, dirs_exist_ok=True)
    e = html.escape
    there, fig, grid, links, wh = spice_helpers(base)
    code = CODE_SPICE
    ns = lambda x: '–' if x is None else f'{x:.1f} ns'
    parts = []

    pads = []
    for pdk, (name, what) in PAD_SETS.items():
        d = f'pads/{pdk}'
        tri = fig(f'{d}/tristate.svg', 'the data bus: turning on, and floating')
        ins = fig(f'{d}/in.svg', 'inputs: pin to core on edges up to 120 ns, and where they switch')
        clk = fig(f'{d}/clk_reset.svg', 'CLK and RESET: the Schmitt-trigger input')
        # two columns of about one height (.pack): the tall figure beside two others
        g = grid(fig(f'{d}/out.svg', 'outputs: edges into 1–250 pF, and their drive'),
                 *([tri, ins, clk] if clk else [ins, tri]), two=True)
        if not g:
            continue
        libs = [(f'{d}/{os.path.basename(f)}', re.sub(r'^(gf180mcu_fd_io__|sg13g2_io_)', '', os.path.basename(f)[:-4]))
                for f in sorted(glob.glob(os.path.join(base, d, '*.lib')))]
        more = links([(f'{d}/summary.txt', 'summary'), (f'{d}/delay_vs_load.svg', 'delay vs load'),
                      (f'{d}/energy_vs_load.svg', 'energy vs load'), (f'{d}/inputs.svg', 'inputs vs edge'),
                      (f'{d}/waveforms.svg', 'waveforms'), (f'{d}/pads.json', 'pads.json')])
        liberty = ', '.join(f'<a href="spice/{p}">{e(label)}</a>' for p, label in libs)
        pads.append((pdk, name, what, f"""<p class="muted">{more}
{'· Liberty: ' + liberty if liberty else ''}</p>
{g}"""))
    pad_part = []
    if pads:
        pad_part.append(f"""<h3 class="sec">The pads</h3>
<p class="muted">Every pad cell the chips use, from the PDK's own netlist with its transistor models, at the
corners the chips are signed off at (<a href="{code}/pads.py">pads.py</a>): the outputs into 1–250 pF, the
data bus's tri-state pads turning on and floating, the inputs on edges up to 120 ns, and the Schmitt-trigger
input CLK and RESET take. Checked in every run against the committed results; their Liberty files
replace the PDKs' own in the chips' pin-timing checks
(<a href="{SERVER}/{REPO}/blob/main/asic/timing/pin_timing.py">pin_timing.py</a>).</p>
<div class="tabset">{tabbar([(pdk, f'{e(name)}<span class="cv">{e(what)}</span>', '') for pdk, name, what, _ in pads], 'PDK', pads[0][0])}
{chr(10).join(f'<div class="tabpane pack" data-tab="{pdk}"{"" if i == 0 else " hidden"}>{body}</div>'
              for i, (pdk, _, _, body) in enumerate(pads))}
</div>""")

    corners = [c for c in ('tt', 'ss', 'ff') if there(f'nmi/nmi_{c}.json')]
    if corners:
        nmi = {c: json.load(open(os.path.join(base, 'nmi', f'nmi_{c}.json'))) for c in corners}
        main_c = 'tt' if 'tt' in nmi else corners[0]
        about = nmi[main_c].get('about', {})
        rows = []
        for c, m in nmi.items():
            cases = m['cases']
            a = cases.get('A', {})
            caught = sum(v['set_ns'] is not None and v['clear_after_clk_ns'] is not None for v in cases.values())
            rows.append(f"<tr data-col=\"{c}\"><td class=\"nw\"><strong>{c}</strong> <span class=\"muted\">{m.get('volts', '')} V, "
                        f"{m.get('temp_c', '')} °C</span></td><td>{caught} of {len(cases)}</td>"
                        f"<td>{ns(a.get('set_ns'))}</td><td>{ns(a.get('clear_after_clk_ns'))}</td>"
                        f"<td>{ns(a.get('held_low_ns'))}</td></tr>")
        ks = list(nmi[main_c]['cases'])
        have = [c for c, *_ in SWITCH_CORNERS if c in corners]
        areas = ''.join(f'<button type="button" class="zone" data-tab="{k}" style="left:{x:.2f}%;width:{w:.2f}%" '
                        f'aria-label="case {k}: {e(about.get(k, ""))}"></button>'
                        for k, x, w in zones(os.path.join(base, 'nmi', f'nmi_{main_c}.svg'), ks))
        over = sw_figure(there, 'the six cases' + (': point at one, or pick it below' if areas else ''), True,
                         {c: f'nmi/nmi_{c}.svg' for c in corners}, have, main_c, wh, areas)
        each = [(k, sw_figure(there, f'{k}: {e(about.get(k, ""))}', True, {c: f'nmi/nmi_{k}_{c}.svg' for c in corners},
                              have, main_c, wh)) for k in ks]
        each = [(k, f) for k, f in each if f]
        g = (f'<div class="cornerset">{sw_bar(have, main_c) if len(have) > 1 else ""}<div class="tabset">'
             f'<div class="figs tabover">{over}</div>'
             + (tabbar([(k, k, f'title="{e(about.get(k, ""))}" aria-label="case {k}: {e(about.get(k, ""))}"') for k, _ in each],
                       'NMI case', each[0][0], 'cases')
                + ''.join(f'<div class="tabpane" data-tab="{k}"{"" if i == 0 else " hidden"}><div class="figs">{f}</div></div>'
                          for i, (k, f) in enumerate(each)) if each else '')
             + '</div></div>')
        parts.append(f"""<h3 class="sec">The NMI pulse catcher</h3>
<p class="muted">The NMOS Z80 takes an NMI pulse of any width -- TwNMI, 80 ns at 4 MHz, is under half a
clock -- not only one a clock edge sees: a flip-flop clocked by the NMI pin itself catches it and holds it
for the core until the next rising CLK edge, which clears it
(<a href="{SERVER}/{REPO}/blob/main/rtl/z80_top.v">z80_top.v</a>). Here it is cut out of the GF180 7-track
chip, from the NMI and CLK pins to the flip-flops -- the pads, the clock tree to its leaf, the cells as Magic
extracts them from the PDK's layouts, on the routed chip's wiring -- and run at each corner with six pulses
(<a href="{code}/nmi.py">nmi.py</a>).</p>
<div class="scroll"><table>
<thead><tr><th>Corner</th><th>Pulses caught and cleared</th><th>NMI pin falls → caught (A)</th>
<th>CLK pin rises → cleared (A)</th><th>The core sees NMI for (A)</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table></div>
{g}""")

    chips = []
    for pdk in sorted(os.listdir(os.path.join(base, 'chip'))) if os.path.isdir(os.path.join(base, 'chip')) else []:
        if (chip := whole_chip(base, pdk)):
            ci = (f'''<p class="muted">The run on GitHub's runners, every corner's figures:
<a href="transistor/">transistor/</a> (<a href="{SERVER}/{REPO}/actions/workflows/transistor.yml">transistor.yml</a>,
by hand).</p>''' if os.path.isfile(os.path.join(out, 'transistor', 'index.html')) else '')
            chips.append(chip + ci)

    parts = chips + parts + pad_part
    if not parts:
        return ''
    return f"""<h2 id="transistor">At transistor level</h2>
<p class="muted">The timing above is OpenSTA's, from the PDKs' Liberty models. Here the chips run as
transistors, in ngspice with the PDKs' own netlists and transistor models, against the NMOS Z80
datasheet's test conditions (<a href="{SERVER}/{REPO}/tree/main/asic/spice">asic/spice</a>).</p>
{chr(10).join(parts)}
{SWITCH_JS}"""


VERDICT = {'clean': 'clean', 'runt': 'runt', 'double': 'extra edge'}
RANK = {'clean': 0, 'runt': 1, 'double': 2}


def computers(src, out):
    """The site's section on the boards of 8-bit computers, over <src>/circuits/ (copied to <out>/circuits/), as
    the pad test-set's run.py wrote its docs/circuits/ (pages.yml fetches it): results.json, and for each
    scenario its circuit drawn (<name>.circuit.svg, set into the page), its waveforms as numbers
    (<name>.json, which CIRCUITS_JS fetches and plots) and as a figure (<name>.svg). One pane: a tab a
    computer, in it a tab a circuit."""
    s = os.path.join(src, 'circuits')
    if not os.path.isfile(os.path.join(s, 'results.json')):
        return ''
    base = os.path.join(out, 'circuits')
    shutil.copytree(s, base, dirs_exist_ok=True)
    e = html.escape
    doc = json.load(open(os.path.join(base, 'results.json')))
    scen = doc.get('scenarios', {})
    boards_of = lambda x: [x["machine"]] + list(x.get("also") or [])     # the boards that have a scenario's circuit
    machines = doc.get('machines') or [{'name': m, 'schematics': []}
                                       for m in dict.fromkeys(m for x in scen.values() for m in boards_of(x))]
    machines = [m for m in machines if m['name'] != 'chip'] + [m for m in machines if m['name'] == 'chip']
    there = lambda f: os.path.isfile(os.path.join(base, f))
    corners = [c for c, *_ in SWITCH_CORNERS]

    def verdicts(x):
        """a circuit's verdict at each corner: the worse of its two runs, as drawn and with parasitics"""
        out = {}
        for c in corners:
            r = x['corners'].get(c, {})
            if r.get('verdict'):
                out[c] = max(r['verdict'], r.get('wired', {}).get('verdict', 'clean'), key=RANK.get)
        return out

    def worst(x):
        return max(verdicts(x).values(), key=RANK.get, default='clean')

    def drawing(n):
        if not there(f'{n}.circuit.svg'):
            return '', ''
        t = open(os.path.join(base, f'{n}.circuit.svg')).read()
        style = ''.join(re.findall(r'<style>(.*?)</style>', t, flags=re.S))
        t = re.sub(r'<style>.*?</style>', '', t, flags=re.S)
        m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', t)
        t = re.sub(r'(<svg[^>]*?) width="[\d.]+" height="[\d.]+"', r'\1', t, count=1)
        return t.replace('<svg ', f'<svg style="max-width:{m.group(1)}px" ', 1).strip() if m else t.strip(), style

    def numbers(n, x):
        have = [c for c in corners if 'figures' in x['corners'].get(c, {}) or 'watch' in x['corners'].get(c, {})]
        if not have:
            return ''
        name = {c: nm for c, nm, _ in SWITCH_CORNERS}
        head = ''.join(f'<th data-gc="{c}">{name[c]}</th>' for c in have)
        rows = []
        for i, w in enumerate(x['corners'][have[0]].get('watch', [])):
            cells = ''
            for c in have:
                y = x['corners'][c]['watch'][i]
                cells += (f'<td data-gc="{c}">{len(y["switched_at"])}'
                          + (f' <span class="vd {y["verdict"]}">{e((x.get("says") or {}).get(y["verdict"]) or VERDICT.get(y["verdict"], y["verdict"]))}</span>'
                             if y['verdict'] != 'clean' else '') + '</td>')
            rows.append(f'<tr><td>{e(w["what"])}: switches, of {w["expect"]} expected</td>{cells}</tr>')
        for f in x['corners'][have[0]].get('figures', {}):
            val = lambda v: f'{v:.2f}' if isinstance(v, float) else e(str(v))
            rows.append(f'<tr><td>{e(f)}</td>' + ''.join(f'<td data-gc="{c}">{val(x["corners"][c].get("figures", {}).get(f, "-"))}</td>'
                                                          for c in have) + '</tr>')
        more = f'<a href="circuits/{n}.svg">The three corners side by side</a>.' if there(f'{n}.svg') else ''
        return f"""<details class="gl-num"><summary>Numbers and sources</summary>
<p class="src">{e(x.get('source', ''))}. {more}</p>
<div class="scroll"><table><thead><tr><th>{e(x['title'])}</th>{head}</tr></thead>
<tbody>{''.join(rows)}</tbody></table></div></details>"""

    css, tabs, panes, first = '', [], [], None
    for m in machines:
        mine = [(n, x) for n, x in scen.items() if m["name"] in boards_of(x)]
        if not mine:
            continue
        chip = m['name'] == 'chip'
        mid = slug(m['name'])
        issues = [n for n, x in mine if worst(x) != 'clean']
        label = 'The chip alone' if chip else m['name']
        if issues:
            tabs.append((mid, f'{e(label)}<span class="n">{len(issues)}</span>',
                         f'class="bad" aria-label="{e(label)}: {len(issues)} {"issue" if len(issues) == 1 else "issues"}"'))
        else:
            tabs.append((mid, e(label), f'class="ok" aria-label="{e(label)}: no issues"'))
        first = first or mid
        sub, bodies = [], []
        on = issues[0] if issues else mine[0][0]
        for n, x in mine:
            v, vs = worst(x), verdicts(x)
            svg, style = drawing(n)
            css = css or style
            title = x.get('tab') or x['title']
            sub.append((n, f'<i class="dot {v}"></i>{e(title)}', f'title="{e(x["title"])}"'))
            plot = (f'<div class="gl-plot" data-name="{n}" data-src="circuits/{n}.json" data-verdicts="{e(json.dumps(vs))}" data-says="{e(json.dumps(x.get("says") or {}))}">'
                    if there(f'{n}.json') else '<div class="gl-plot">')
            plot += (f'<a class="gl-static" href="circuits/{n}.svg"><img src="circuits/{n}.svg"{img_wh(os.path.join(base, n + ".svg"))} '
                     f'alt="{e(x["title"])}: waveforms" loading="lazy"></a>' if there(f'{n}.svg') else '') + '</div>'
            bodies.append(f"""<div class="tabpane gl-sc" data-tab="{n}"{'' if n == on else ' hidden'}>
<p class="gl-q"><span class="vd {v}">{e((x.get('says') or {}).get(v) or VERDICT.get(v, v))}</span> <strong>{e(x.get('ask') or x['title'])}</strong>
{e(x.get('answer') or x.get('found', ''))}</p>
<div class="gl-body">{f'<div class="gl-circ">{svg}</div>' if svg else ''}{plot}</div>
{numbers(n, x)}</div>""")
        links = ' · '.join(f'<a href="{e(url)}">{e(lab)}</a>' for lab, url in m.get('schematics', []))
        head = ('<span class="src">No board: its own pads, timed by OpenSTA on the final netlist.</span>' if chip else
                f'<span class="src">Read from: {links}</span>' if links else '')
        note = f'<p class="gl-note src">{e(m["note"])}</p>' if m.get('note') else ''
        bar = tabbar(sub, f'{label}: circuits', on, 'gl-sub') if len(sub) > 1 else ''
        panes.append(f"""<div class="tabpane gl-pane" data-tab="{mid}"{'' if mid == first else ' hidden'}>
<div class="tabset gl-set">{bar}<p class="gl-from">{head}</p>{note}
{chr(10).join(bodies)}</div></div>""")

    wired_note = ('Each circuit is run as drawn and again with the estimated inductance of the chip\'s leads and the board\'s '
                  'tracks: "ideal wiring" and "with parasitics" under each plot.'
                  if any('wired' in r for x in scen.values() for r in x['corners'].values()) else '')
    n_boards = sum(1 for m in machines if m['name'] != 'chip' and any(m["name"] in boards_of(x) for x in scen.values()))
    pal = doc.get('palette') or {}
    series = ''.join(f'--s{i + 1}:{c};' for i, c in enumerate(pal.get('light', [])))
    dark = ''.join(f'--s{i + 1}:{c};' for i, c in enumerate(pal.get('dark', [])))
    return f"""<h2 id="boards">On the boards of 8-bit computers</h2>
<p class="muted">Can a pad switch twice in one clock? A CMOS pad is faster and stronger than the NMOS Z80's pins
that these boards were built around. The GF180 chip's pads at transistor level in ngspice
{e(str(doc.get('simulator', '')))}, at three corners, on circuits read from the schematics of {n_boards} computers.
{wired_note}
Green: every watched node switches as often as it should. A number: the circuits where one switches more often.</p>
<style>{css}
.gl{{{series}}}
@media (prefers-color-scheme: dark){{.gl{{{dark}}}}}</style>
<div class="gl tabset" id="gl">
{tabbar(tabs, 'Computer', first, 'gl-tabs')}
{chr(10).join(panes)}
</div>"""


def ci_page(src, out):
    """transistor/index.html: the whole chip as transistor.yml last ran it on GitHub's runners -- its
    artifact transistor-gf180mcu, downloaded into <src>/transistor/spice/ (chip/<pdk>/ as chip.py's
    committed runs, and run.json: the run, its commit, the Targets run whose GDS it extracted) -- with
    every corner's figures. False when there is no such run."""
    s = os.path.join(src, 'transistor', 'spice')
    if not os.path.isdir(os.path.join(s, 'chip')):
        return False
    # a run whose pins differ from the RTL's or that fails an AC parameter fails (chip.py), and is not
    # shown -- nor are the runs from before that check
    bad = []
    for p in sorted(glob.glob(os.path.join(s, 'chip', '**', 'results.json'), recursive=True)):
        r = json.load(open(p))
        if r.get('functional_mismatches') or not all(q['pass'] for q in r.get('parameters') or []):
            bad.append(os.path.relpath(p, s))
    if bad:
        print(f'{s}: not published: its pins or AC parameters failed ({", ".join(bad)})')
        return False
    page_dir = os.path.join(out, 'transistor')
    base = os.path.join(page_dir, 'spice')
    shutil.copytree(s, base, dirs_exist_ok=True)
    e = html.escape
    meta = json.load(open(os.path.join(s, 'run.json'))) if os.path.isfile(os.path.join(s, 'run.json')) else {}
    run = (f'<a href="{SERVER}/{REPO}/actions/runs/{meta["run_id"]}">transistor.yml run</a>'
           if meta.get('run_id') else 'transistor.yml run')
    sha = meta.get('sha', '')
    commit = f'<a href="{SERVER}/{REPO}/commit/{sha}">{e(meta.get("ref", "main"))} @ {sha[:7]}</a>' if sha else ''
    gds = (f', the layout from <a href="{SERVER}/{REPO}/actions/runs/{meta["targets_run"]}">Targets run '
           f'{meta["targets_run"]}</a>' if meta.get('targets_run') else '')
    chips = [whole_chip(base, pdk,
                        how=f'on GitHub\'s runners by <a href="{SERVER}/{REPO}/blob/main/.github/workflows/'
                            f'transistor.yml">transistor.yml</a>, each corner in windows of one job each')
             for pdk in sorted(os.listdir(os.path.join(base, 'chip')))]
    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>rz80 at transistor level</title>
<style>
{SITE_CSS}</style>
</head>
<body>
<main>
<h1>rz80 at transistor level</h1>
<p class="muted">The chip's layout run as transistors in ngspice, from the latest {run}{' on ' + commit if commit else ''}
{e(meta.get('date', ''))}{gds}. <a href="../">All builds</a>.</p>
{chr(10).join(c for c in chips if c) or '<p>no runs in this artifact</p>'}
<footer>transistor.yml runs by hand (Actions, "Transistor", Run workflow); its artifact transistor-gf180mcu
stays on the <a href="{SERVER}/{REPO}/actions/workflows/transistor.yml">Actions</a> tab for 90 days.</footer>
</main>
{SWITCH_JS}
</body>
</html>
"""
    open(os.path.join(page_dir, 'index.html'), 'w').write(page)
    print(f'{page_dir}/index.html: {sum(bool(c) for c in chips)} chips at transistor level')
    return True


def md_inline(text):
    """the Markdown inside a table cell -- [links](url) and `code` -- as HTML"""
    t = html.escape(text, quote=False)
    t = re.sub(r'\[([^\]]+)\]\(([^)\s]+)\)', lambda m: f'<a href="{html.escape(m.group(2))}">{m.group(1)}</a>', t)
    return re.sub(r'`([^`]+)`', r'<code>\1</code>', t)


BENCH_REF = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), 'cfast', 'bench', 'ref')


def cpu_short(name):
    """Intel Core i7-7700 of Intel(R) Core(TM) i7-7700 CPU @ 3.60GHz (scripts/cfast_bench.py's, for its chart's title)"""
    name = re.sub(r'\((R|TM|tm)\)', '', name)
    name = re.sub(r'\s+(CPU\b.*|@.*|\d+-Core Processor.*|Processor.*)$', '', name)
    return re.sub(r'\s+', ' ', name).strip()


def bench_svg(b):
    """The chart of a bench.json as scripts/cfast_bench.py draws it today, or None when it cannot. A run's
    own bench.svg is as old as the run: a change to the chart would wait for every machine's next run."""
    try:
        spec = importlib.util.spec_from_file_location('cfast_bench', os.path.join(BENCH_REF, '..', '..', '..', 'scripts', 'cfast_bench.py'))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.svg(b['results'], b['machine'], mod.run_of(b))
    except Exception as err:
        print(f"dist.py: scripts/cfast_bench.py did not draw a chart ({err!r}): the run's own bench.svg is used", file=sys.stderr)
        return None


def bench_run(d, out, chart, said):
    """One run of scripts/cfast_bench.py (bench.json and bench.svg in d): (its bench.json, its CPU in short, its
    chart -- drawn again from bench.json to <out>/<chart>, or bench.svg copied -- and table), or None when
    there is none. said(b) is the sentence over the chart."""
    if not os.path.isfile(os.path.join(d, 'bench.json')):
        return None
    e = html.escape
    b = json.load(open(os.path.join(d, 'bench.json')))
    m, res = b['machine'], b['results']
    fig, drawn = '', bench_svg(b)
    if drawn:
        open(os.path.join(out, chart), 'w').write(drawn)
    elif os.path.isfile(os.path.join(d, 'bench.svg')):
        shutil.copy(os.path.join(d, 'bench.svg'), os.path.join(out, chart))
    if os.path.isfile(os.path.join(out, chart)):
        fig = (f'<div class="figs"><figure><img src="{chart}"{img_wh(os.path.join(out, chart))} '
               f'alt="ZEXDOC million instructions a second, per emulator, on {e(cpu_short(m.get("cpu", "")))}" loading="lazy"></figure></div>')
    base = next((r for r in res if r['binary'] == 'zexfast'), res[0])
    build = any(r.get('build') for r in res)
    # a build without the flags all have: "-flto, padded jumps" of "-O3 -flto, padded jumps"
    lay = lambda w: (w[len(b.get('flags', '')):].lstrip(' ,') if w.startswith(b.get('flags', '')) else w) or 'none of them'
    rows = ''.join(
        f"<tr><td class=\"nw\">{'<strong>' + e(r['name']) + '</strong>' if r is base else e(r['name'])}</td>"
        f"<td>{e(r['steps'])}</td><td>{r['minstr']:.1f}</td><td>{r['mhz']:.0f} MHz</td>"
        f"<td>{r['minstr'] / base['minstr']:.2f}×</td>" + (f"<td class=\"nw\">{e(lay(r.get('build', '')))}</td>" if build else '')
        + f"<td class=\"muted\">{md_inline(r.get('about', ''))}</td></tr>"
        for r in res)
    ver = re.search(r'\d+\.\d+(\.\d+)?', m.get('compiler', ''))
    cc = m.get('compiler', '').split(' (')[0].split(' version')[0] + (' ' + ver.group(0) if ver else '')
    commit = (f'<a href="{SERVER}/{REPO}/commit/{m["commit"]}">{e(m["commit"])}</a>') if m.get('commit') else ''
    how = (f"{b['instructions'] / 1e6:g} million instructions, the best of {b['rounds']} rounds of CPU time; {e(cc)} "
           f"{e(b.get('flags', ''))}" + (f", each emulator in the fastest of its {len(b['layouts'])} builds on this CPU"
                                         if len(b.get('layouts', [])) > 1 else ''))
    return b, cpu_short(m.get('cpu', '')), f"""<p class="muted">{said(b, commit)} {how}.</p>
{fig}
<div class="scroll"><table>
<thead><tr><th>Emulator</th><th>Sees every</th><th>ZEXDOC Minstr/s</th><th>Z80 clock</th><th>Against cfast</th>
{'<th>Fastest with</th>' if build else ''}<th>What it is</th></tr></thead>
<tbody>{rows}</tbody></table></div>"""


def cfast_bench(src, out):
    """The C model's speed, measured three times by scripts/cfast_bench.py: ci.yml's latest cfast-bench
    artifact (<src>/cfast-bench/), on whichever CPU GitHub gave that run; macos.yml's latest
    cfast-bench-macos (<src>/cfast-bench-macos/), on GitHub's Apple silicon with Apple's clang; and the
    repository's reference run (cfast/bench/ref/, make cfast_bench_ref), on a machine that stays the same.
    A tab each, named by its CPU, with its chart -- <out>/cfast-bench.svg, cfast-bench-macos.svg and
    cfast-bench-ref.svg, fixed addresses, which cfast/BENCHMARK.md shows -- and its table. '' when there
    is none of them."""
    e = html.escape

    def ci_said(b, commit, workflow='ci.yml', more='Every push measures again, on one of several CPUs.'):
        m = b['machine']
        run = (f'<a href="{SERVER}/{REPO}/actions/runs/{m["run"]}">{workflow} run</a>' if m.get('run') else f'{workflow} run')
        return (f"<strong>{e(m.get('cpu', ''))}</strong>: the CPU GitHub gave the latest {run} on "
                f"{e(m.get('ref') or 'main')}{' @ ' + commit if commit else ''}, {e(m.get('date', ''))}. {more}")

    def mac_said(b, commit):
        return ci_said(b, commit, 'macos.yml', "A virtual machine, and no run is held to one core there: "
                       "its numbers move more from run to run. Every push to main that changes code measures again.")

    def ref_said(b, commit):
        m = b['machine']
        return (f"<strong>{e(m.get('cpu', ''))}</strong>: one machine that stays the same, measured by hand "
                f"(make cfast_bench_ref){' at ' + commit if commit else ''}, {e(m.get('date', ''))}.")

    runs = [(key, label, r) for key, label, r in (
        ('ci', "GitHub's Linux runner", bench_run(os.path.join(src, 'cfast-bench'), out, 'cfast-bench.svg', ci_said)),
        ('mac', "GitHub's macOS runner", bench_run(os.path.join(src, 'cfast-bench-macos'), out, 'cfast-bench-macos.svg', mac_said)),
        ('ref', 'Reference machine', bench_run(BENCH_REF, out, 'cfast-bench-ref.svg', ref_said))) if r]
    if not runs:
        return ''
    if len(runs) > 1:
        bar = tabbar([(key, f'{e(label)}<span class="cpu">{e(cpu)}</span>', '') for key, label, (_, cpu, _) in runs],
                     'Measured on', runs[0][0])
        body = (f'<div class="tabset">{bar}' + ''.join(
            f'<div class="tabpane" data-tab="{key}"{"" if i == 0 else " hidden"}>{pane}</div>'
            for i, (key, _, (_, _, pane)) in enumerate(runs)) + '</div>')
    else:
        body = runs[0][2][2]
    return f"""<h2 id="cfast">The C model, for emulators</h2>
<p class="muted">cfast is the C model generated into a phase engine: every half clock the same pins as the model
and the RTL (make cfast_identity), at the speed an emulator needs. Here it runs against four other C Z80
emulators on the same ZEXDOC instructions, each built the way it runs fastest on the CPU it is measured on.
The tables add cfast stepped a half clock per call and the model it is generated from.
How, and what the columns mean:
<a href="{SERVER}/{REPO}/blob/main/cfast/BENCHMARK.md">cfast/BENCHMARK.md</a>.</p>
{body}"""


SITE_CSS = ''':root { --bg: #f7f7f5; --fg: #1c1c1a; --muted: #6a6a64; --card: #fff; --line: #e2e1dc; --link: #1f55c0; }
@media (prefers-color-scheme: dark) {
  :root { --bg: #141414; --fg: #ebeae6; --muted: #a2a19b; --card: #1d1d1c; --line: #34332f; --link: #8fb1ff; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--fg); font: 15px/1.5 system-ui, -apple-system, "Segoe UI", Roboto, sans-serif; }
main { max-width: 1120px; margin: 0 auto; padding: 32px 16px 48px; }
h1 { font-size: 26px; margin: 0 0 6px; }
h2 { font-size: 19px; margin: 36px 0 6px; }
h3 { font-size: 16px; margin: 0; }
p { margin: 0 0 12px; }
a { color: var(--link); }
@media (prefers-reduced-motion: no-preference) { html { scroll-behavior: smooth; } }
/* the section bar between the opening paragraph and the first section: sticks to the top once the page
   scrolls past it; --navh is its height (set by NAV_JS), which anchored headings and the corner switch
   keep clear of. The first section's title follows it at the bar's own spacing, not a section's. */
.withnav { --navh: 42px; }
.sitenav { position: sticky; top: 0; z-index: 3; display: flex; flex-wrap: wrap; align-items: baseline;
  gap: 2px 10px; margin: 10px 0 14px; padding: 8px 0; background: var(--bg); border-bottom: 1px solid var(--line);
  font-size: 15px; }
.sitenav a { font-weight: 600; text-decoration: none; }
.sitenav a:hover { text-decoration: underline; }
.sitenav span { color: var(--muted); }
@media (max-width: 480px) { .sitenav { font-size: 13.5px; column-gap: 6px; } }   /* one line from 375 px */
.sitenav + h2 { margin-top: 14px; }
h2[id] { scroll-margin-top: calc(var(--navh, 0px) + 12px); }
.muted, .size { color: var(--muted); }
.size { font-size: 12px; }
.pdk { background: var(--card); border: 1px solid var(--line); border-radius: 10px; overflow: hidden;
  margin: 0 0 16px; }
.pics { display: grid; grid-template-columns: repeat(3, 1fr); gap: 1px; background: var(--line); }
figure { margin: 0; position: relative; background: #0d1117; }
picture { display: block; }
figure img, .noimg { display: block; width: 100%; height: auto; object-fit: contain; }
.pics figure:not(.wide) img, .noimg { aspect-ratio: 1; }
.noimg { display: grid; place-items: center; color: #888; }
.pics .wide { grid-column: 1 / -1; }
figcaption { position: absolute; left: 8px; top: 8px; padding: 1px 7px; border-radius: 4px; font-size: 12px;
  color: #d6dbe1; background: rgba(13, 17, 23, .75); }
.body { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 4px 28px;
  padding: 14px 16px 6px; border-top: 1px solid var(--line); }
.body .muted { font-size: 13px; margin: 0 0 8px; }
h4 { font-size: 13px; color: var(--muted); font-weight: 600; margin: 2px 0 6px; }
.legend { list-style: none; padding: 0; margin: 0 0 10px; font-size: 13px; }
.legend li { display: flex; align-items: center; gap: 7px; }
.swatch { width: 10px; height: 10px; border-radius: 2px; flex: none; }
.figs { display: grid; gap: 12px; margin: 8px 0 18px; align-items: start; }
.figs.two { grid-template-columns: repeat(2, 1fr); }
.figs figure { background: var(--card); border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
.figs .wide { grid-column: 1 / -1; }
.figs figcaption { position: static; display: block; border-radius: 0; padding: 5px 10px; font-size: 13px;
  color: var(--muted); background: var(--card); border-top: 1px solid var(--line); }
h3.sec { margin: 26px 0 4px; }
.figtitle { margin: 14px 0 0; font-size: 14px; }
details { margin: 0 0 14px; }
summary { cursor: pointer; color: var(--link); font-size: 14px; margin: 0 0 6px; }
@media (max-width: 640px) {
  .pics, .figs.two { grid-template-columns: 1fr; }
}
dl { display: grid; grid-template-columns: auto 1fr; gap: 2px 12px; margin: 0 0 10px; font-size: 14px; }
dt { color: var(--muted); }
dd { margin: 0; font-variant-numeric: tabular-nums; }
.scroll { overflow-x: auto; }
table { width: 100%; border-collapse: collapse; background: var(--card); border: 1px solid var(--line); font-size: 14px; }
th, td { text-align: left; padding: 10px 12px; border-bottom: 1px solid var(--line); vertical-align: top; }
th { color: var(--muted); font-weight: 600; font-size: 13px; white-space: nowrap; }
td a, td.nw { white-space: nowrap; }
footer { color: var(--muted); font-size: 13px; margin-top: 36px; }
[hidden] { display: none !important; }
.cornerset { margin: 8px 0 18px; }
.cornerset .figs { margin: 0; }
.cornersw { position: sticky; top: var(--navh, 0px); z-index: 2; display: flex; flex-wrap: wrap; gap: 6px; padding: 8px 0;
  background: var(--bg); }
.cornersw button { font: inherit; font-size: 14px; padding: 4px 12px; border: 1px solid var(--line);
  border-radius: 999px; background: var(--card); color: var(--fg); cursor: pointer; }
.cornersw button[aria-checked="true"] { background: var(--link); border-color: var(--link); color: var(--bg); }
.cornersw button:focus-visible { outline: 2px solid var(--link); outline-offset: 2px; }
.cornersw .cv { margin-left: 7px; font-size: 12px; opacity: .8; }
tr.sel > td, th.sel, td.sel { background: color-mix(in srgb, var(--link) 10%, var(--card)); }
/* a verdict's badge, a cell's small print */
.vd { display: inline-block; padding: 0 8px; border-radius: 999px; border: 1px solid var(--line); font-size: 12px;
  font-weight: 600; white-space: nowrap; color: var(--muted); }
.vd.clean { border-color: #0aac23; }
.vd.runt { border-color: #b7791f; color: #b7791f; }
.vd.double { border-color: #c62f2f; background: #c62f2f; color: #fff; }
.src { font-size: 12.5px; color: var(--muted); }
/* tabs (tabbar, TABS_JS): the corner switch's pills over one pane of several; a figure whose areas pick a tab */
.tabsw { display: flex; flex-wrap: wrap; gap: 6px; padding: 8px 0; }
.tabsw button { font: inherit; font-size: 14px; padding: 4px 12px; border: 1px solid var(--line);
  border-radius: 999px; background: var(--card); color: var(--fg); cursor: pointer; }
.tabsw button[aria-selected="true"] { background: var(--link); border-color: var(--link); color: var(--bg); }
.tabsw button:focus-visible { outline: 2px solid var(--link); outline-offset: 2px; }
.tabsw .cpu { margin-left: 7px; font-size: 12px; opacity: .8; }
.tabset > .tabpane > .figs, .figs.tabover { margin: 0; }
.tabpane > p.muted { margin: 0 0 8px; font-size: 14px; }
/* a pane of figures of unlike heights: two columns, each filled */
.pack > .figs.two { display: block; columns: 2; column-gap: 12px; }
.pack > .figs.two figure { break-inside: avoid; margin: 0 0 12px; }
@media (max-width: 760px) { .pack > .figs.two { columns: 1; } }
.over { position: relative; }
.over .zone { position: absolute; top: 0; bottom: 0; border: 0; padding: 0; background: transparent; cursor: pointer; }
.over .zone.on { background: color-mix(in srgb, var(--link) 11%, transparent); box-shadow: inset 0 3px 0 var(--link); }
.over .zone:focus-visible { outline: 2px solid var(--link); outline-offset: -2px; }
/* the boards section (computers, CIRCUITS_JS): a tab a computer, green or with its count of issues; in its
   pane a tab a circuit, the circuit drawn and one plot with its corner and case */
.gl { --good: #0aac23; --goodink: #06791a; --bad: #c62f2f; --warn: #fbb315; margin: 0 0 18px; }
@media (prefers-color-scheme: dark) { .gl { --goodink: #4fd465; } }
.gl-tabs { padding-top: 2px; }
.gl-tabs button, .gl-sub button { display: inline-flex; align-items: center; gap: 6px; }
.gl-tabs button.ok { border-color: var(--good); background: color-mix(in srgb, var(--good) 13%, var(--card)); }
.gl-tabs button.ok::before { content: "\\2713"; color: var(--goodink); font-weight: 700; }
.gl-tabs .n { display: inline-grid; place-items: center; min-width: 19px; height: 19px; padding: 0 5px;
  border-radius: 10px; background: var(--bad); color: #fff; font-size: 12px; font-weight: 700; line-height: 1; }
.gl-tabs button[aria-selected="true"], .gl-sub button[aria-selected="true"] { background: var(--card);
  border-color: var(--fg); color: var(--fg); box-shadow: 0 0 0 1.5px var(--fg); font-weight: 600; }
.gl-tabs button.ok[aria-selected="true"] { background: color-mix(in srgb, var(--good) 13%, var(--card)); }
.gl-pane { background: var(--card); border: 1px solid var(--line); border-radius: 10px; padding: 6px 14px 10px; }
.gl-set { display: flex; flex-wrap: wrap; align-items: center; gap: 0 14px; }
.gl-set > .tabpane { flex: 0 0 100%; min-width: 0; }
.gl-from { margin: 4px 0 4px auto; }
.gl-set > .gl-note { flex: 0 0 100%; margin: 0 0 2px; }
.gl-sub { padding: 6px 0 4px; }
.gl-sub button { font-size: 13px; padding: 3px 10px; }
.gl-sub em { font-style: normal; color: var(--muted); }
.dot { display: inline-block; width: 9px; height: 9px; border-radius: 50%; background: var(--good); flex: none; }
.dot.runt { background: var(--warn); border-radius: 0; }
.dot.double { background: var(--bad); border-radius: 2px; transform: rotate(45deg); }
.gl-q { margin: 8px 0; font-size: 14.5px; }
.gl-body { display: grid; grid-template-columns: minmax(0, 47fr) minmax(0, 56fr); gap: 8px 20px; align-items: start; }
@media (max-width: 860px) { .gl-body { grid-template-columns: minmax(0, 1fr); } }
.gl-circ svg { display: block; width: 100%; height: auto; }
.gl-static img { display: block; max-width: 100%; height: auto; background: var(--card); border-radius: 6px; }
.gl-ctl { display: flex; flex-wrap: wrap; gap: 6px 10px; align-items: center; }
.seg { display: inline-flex; flex-wrap: wrap; border: 1px solid var(--line); border-radius: 8px; overflow: hidden; }
.seg button { font: inherit; font-size: 13px; padding: 3px 10px; border: 0; background: none; color: var(--fg);
  cursor: pointer; display: inline-flex; align-items: center; gap: 6px; }
.seg button + button { border-left: 1px solid var(--line); }
.seg button[aria-checked="true"], .seg button[aria-pressed="true"] { background: var(--fg); color: var(--card); }
.seg button:disabled { opacity: .4; cursor: default; }
.seg .lead { font-size: 12.5px; color: var(--muted); padding: 3px 2px 3px 10px; align-self: center; }
.gl-circ [data-fix] { opacity: .3; transition: opacity .15s; }
.gl-circ [data-fix].on { opacity: 1; }
.seg button:focus-visible, .gl-legend button:focus-visible, .gl-reset:focus-visible, .gl-svg:focus-visible {
  outline: 2px solid var(--link); outline-offset: -2px; }
.gl-reset { font: inherit; font-size: 13px; padding: 3px 10px; border: 1px solid var(--line); border-radius: 8px;
  background: var(--card); color: var(--link); cursor: pointer; }
.gl-legend { display: flex; flex-wrap: wrap; gap: 0 4px; margin: 6px 0 0; }
.gl-legend button { font: inherit; font-size: 12.5px; padding: 2px 6px; border: 0; border-radius: 6px; background: none;
  color: var(--fg); cursor: pointer; display: inline-flex; align-items: center; gap: 6px; }
.gl-legend button[aria-pressed="false"] { color: var(--muted); text-decoration: line-through; }
.gl-legend button[aria-pressed="false"] .key { opacity: .3; }
.key { display: inline-block; width: 16px; height: 3px; border-radius: 2px; flex: none; }
.gl-wrap { position: relative; }
.gl-svg { display: block; width: 100%; touch-action: pan-y; cursor: crosshair; user-select: none; -webkit-user-select: none; }
.gl-svg text { font-size: 11px; fill: var(--muted); }
.gl-grid { stroke: var(--line); }
.gl-ref { stroke: var(--muted); stroke-width: 1.5; stroke-dasharray: 6 4; }
.gl-band { fill: var(--muted); opacity: .07; }
.gl-mark { fill: var(--bad); opacity: .2; }
.gl-mark.runt { fill: var(--warn); opacity: .24; }
.gl-line { fill: none; stroke-width: 2; stroke-linejoin: round; stroke-linecap: round; }
.gl-hair { stroke: var(--muted); }
.gl-pt { stroke: var(--card); stroke-width: 2; }
.gl-sel { fill: var(--link); opacity: .15; }
.gl-tip { position: absolute; pointer-events: none; z-index: 2; padding: 6px 9px; border: 1px solid var(--line);
  border-radius: 8px; background: var(--card); box-shadow: 0 2px 10px rgba(0, 0, 0, .16); font-size: 12.5px; white-space: nowrap; }
.gl-tip .h, .gl-tip span { color: var(--muted); }
.gl-tip .r { display: flex; align-items: center; gap: 6px; }
.gl-tip b { font-variant-numeric: tabular-nums; }
.gl-why { margin: 2px 0 0; font-size: 13px; }
.gl-why .dot { margin-right: 2px; }
.gl-hint { margin: 2px 0 0; font-size: 12px; color: var(--muted); }
.gl-num { margin: 8px 0 0; }
.gl-num table { font-size: 13px; }
.gl-num th, .gl-num td { padding: 5px 10px; }
'''

# the corner switch (switched()): every switch on the page shows one corner -- its figures' images
# swapped in place, its rows and columns in the tables marked; arrow keys step through the corners
SWITCH_JS = '''<script>
(function () {
  var groups = document.querySelectorAll('.cornersw');
  if (!groups.length) return;
  var night = window.matchMedia('(prefers-color-scheme: dark)');
  function dark(p) { return p.slice(0, -4) + '.dark.svg'; }
  function pick(c) {
    document.querySelectorAll('.cornersw button').forEach(function (b) {
      var on = b.getAttribute('data-corner') === c;
      b.setAttribute('aria-checked', on ? 'true' : 'false');
      b.tabIndex = on ? 0 : -1;
    });
    document.querySelectorAll('img.sw').forEach(function (img) {
      var p = img.getAttribute('data-' + c), f = img.closest('figure');
      f.hidden = !p;
      if (p && img.getAttribute('src') !== p) {
        var s = img.parentNode.querySelector('source');      // the figure's dark twin (dark_pictures)
        if (s) s.setAttribute('srcset', dark(p));
        img.setAttribute('src', p);
        img.closest('a').setAttribute('href', p);
      }
    });
    document.querySelectorAll('.cname').forEach(function (n) { n.textContent = c; });
    document.querySelectorAll('[data-col]').forEach(function (n) {
      n.classList.toggle('sel', n.getAttribute('data-col') === c);
    });
  }
  var loaded = false;
  function preload() {   // every corner's figures, so the first switch is instant too
    if (loaded) return;
    loaded = true;
    document.querySelectorAll('img.sw').forEach(function (img) {
      ['ss', 'tt', 'ff'].forEach(function (c) {
        var p = img.getAttribute('data-' + c);
        if (p) new Image().src = img.parentNode.querySelector('source') && night.matches ? dark(p) : p;
      });
    });
  }
  groups.forEach(function (g) {
    g.addEventListener('pointerenter', preload);
    g.addEventListener('focusin', preload);
    g.addEventListener('click', function (ev) {
      var b = ev.target.closest('button');
      if (b) pick(b.getAttribute('data-corner'));
    });
    g.addEventListener('keydown', function (ev) {
      var bs = Array.prototype.slice.call(g.querySelectorAll('button')), i = bs.indexOf(document.activeElement);
      var d = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[ev.key];
      if (i < 0 || !d) return;
      ev.preventDefault();
      var b = bs[(i + d + bs.length) % bs.length];
      pick(b.getAttribute('data-corner'));
      b.focus();
    });
  });
  var on = document.querySelector('.cornersw [aria-checked="true"]');
  if (on) pick(on.getAttribute('data-corner'));
})();
</script>'''


# tabs (tabbar()): a .tabset shows the one .tabpane its selected tab names; arrow keys step through the
# tabs. A .tabover figure's .zone areas select too, on a click anywhere and when a mouse passes over
# them. Sets nest (each handles its own children) and say "tabpick" when one is shown.
TABS_JS = r'''<script>
(function () {
  function init(set) {
    var bar = set.querySelector(':scope > [role=tablist]');
    if (!bar) return;
    var tabs = Array.prototype.slice.call(bar.querySelectorAll('[role=tab]'));
    var zones = set.querySelectorAll(':scope > .tabover .zone');
    function pick(name, focus) {
      tabs.forEach(function (b) {
        var on = b.getAttribute('data-tab') === name;
        b.setAttribute('aria-selected', on ? 'true' : 'false');
        b.tabIndex = on ? 0 : -1;
        if (on && focus) b.focus();
      });
      set.querySelectorAll(':scope > .tabpane').forEach(function (p) { p.hidden = p.getAttribute('data-tab') !== name; });
      zones.forEach(function (z) { z.classList.toggle('on', z.getAttribute('data-tab') === name); });
      set.dispatchEvent(new CustomEvent('tabpick', {detail: name, bubbles: true}));
    }
    bar.addEventListener('click', function (ev) {
      var b = ev.target.closest('[role=tab]');
      if (b) pick(b.getAttribute('data-tab'));
    });
    bar.addEventListener('keydown', function (ev) {
      var i = tabs.indexOf(document.activeElement);
      var d = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[ev.key];
      if (i < 0 || !d) return;
      ev.preventDefault();
      pick(tabs[(i + d + tabs.length) % tabs.length].getAttribute('data-tab'), true);
    });
    zones.forEach(function (z) {
      var name = z.getAttribute('data-tab');
      z.addEventListener('click', function () { pick(name); });
      z.addEventListener('pointerenter', function (ev) { if (ev.pointerType === 'mouse') pick(name); });
    });
    var on = bar.querySelector('[aria-selected="true"]') || tabs[0];
    if (on) pick(on.getAttribute('data-tab'));
  }
  document.querySelectorAll('.tabset').forEach(init);
})();
</script>'''


# the boards section's plots (computers()): each .gl-plot fetches its scenario's waveforms when first
# shown and draws one plot of them -- the corner and, where a scenario was run several ways, the case
# chosen above it; the legend turns traces off; the pointer (or the arrow keys) reads every trace at one
# time; a drag along the plot zooms into that time, a double click or Reset goes back. The corner is
# one for the whole section. Where the case on show is not clean, the stretch of time in which it goes
# wrong (the case's "marks") is shaded in its verdict's colour, and a line under the plot says what is
# wrong there.
CIRCUITS_JS = r'''<script>
(function () {
  var root = document.getElementById('gl');
  if (!root || !window.fetch) return;
  var SVG = 'http://www.w3.org/2000/svg';
  var CORNERS = [['ss', 'Slow', '4.5 V, 125 °C'], ['tt', 'Typical', '5.0 V, 25 °C'], ['ff', 'Fast', '5.5 V, −40 °C']];
  var WORD = {clean: 'clean', runt: 'runt', double: 'extra edge'};
  var corner = 'tt', plots = [], uid = 0;

  function el(tag, attrs, text) {
    var n = document.createElement(tag), k;
    for (k in attrs || {}) n.setAttribute(k, attrs[k]);
    if (text != null) n.textContent = text;
    return n;
  }
  function sv(tag, attrs, text) {
    var n = document.createElementNS(SVG, tag), k;
    for (k in attrs || {}) n.setAttribute(k, attrs[k]);
    if (text != null) n.textContent = text;
    return n;
  }
  function step(span, n) {          // a round tick step that gives about n ticks
    var raw = span / n, p = Math.pow(10, Math.floor(Math.log(raw) / Math.LN10)), f = raw / p;
    return (f < 1.5 ? 1 : f < 3.5 ? 2 : f < 7.5 ? 5 : 10) * p;
  }
  function at(tr, t) {              // a trace's level at a time, between its points
    var a = 0, b = tr.t.length - 1, m;
    if (t < tr.t[0] || t > tr.t[b]) return null;
    while (b - a > 1) { m = (a + b) >> 1; if (tr.t[m] <= t) a = m; else b = m; }
    return tr.t[b] === tr.t[a] ? tr.v[a] : tr.v[a] + (tr.v[b] - tr.v[a]) * (t - tr.t[a]) / (tr.t[b] - tr.t[a]);
  }
  function fmt(x) { return (Math.round(x * 10) / 10).toString(); }

  // Where the case on show goes wrong: its marks [from, to, signal, what is wrong] as spans of pixels [from, to, [marks]],
  // each widened until it can be seen (a single edge is a moment in the data) and joined with one it touches.
  function spans(p, v) {
    var g = p.geo, out = [];
    (v.marks || []).forEach(function (k) {
      if (k[1] < g.x0 || k[0] > g.x1) return;
      var a = g.X(Math.max(k[0], g.x0)) - 3, b = g.X(Math.min(k[1], g.x1)) + 3, mid = (a + b) / 2, last = out[out.length - 1];
      if (b - a < 14) { a = mid - 7; b = mid + 7; }
      a = Math.max(g.m.l, a);
      b = Math.min(g.m.l + g.pw, b);
      if (last && a <= last[1] + 2) { last[1] = Math.max(last[1], b); last[2].push(k); } else out.push([a, b, [k]]);
    });
    return out;
  }

  // Under the plot: what the shading is, a signal and what is wrong with it there, each once.
  function why(p, v) {
    var seen = [], n = 0;
    p.why.textContent = '';
    (v.marks || []).forEach(function (k) {
      var key = k[2] + '\n' + k[3];
      if (!k[3] || seen.indexOf(key) >= 0) return;
      seen.push(key);
      if (n++ === 0) {
        p.why.appendChild(el('i', {'class': 'dot ' + v.verdict}));
        p.why.appendChild(document.createTextNode(' Shaded: '));
      } else p.why.appendChild(document.createTextNode('; '));
      if (k[2]) p.why.appendChild(el('b', null, k[2]));
      p.why.appendChild(document.createTextNode((k[2] ? ': ' : '') + k[3]));
    });
    if (n) p.why.appendChild(document.createTextNode('.'));
    p.why.hidden = !n;
  }

  function views(p) { return p.data.corners[corner] || p.data.corners.tt || []; }
  function view(p) {
    var vs = views(p), i;
    for (i = 0; i < vs.length; i++) if (vs[i].label === p.view) return vs[i];
    return vs[0];
  }

  // The label of the case reached from the one on show by taking `o` for choice k, or, for the first choice,
  // by flipping the fix `flip` (or, with on, by having it on). A base without the fixes now on drops them.
  function swap(p, k, o, flip, on) {
    var parts = view(p).label.split(', '), first = parts[0].split(' + '), base = first[0], fx = first.slice(1);
    if (flip) {
      if (fx.indexOf(flip) < 0) fx.push(flip); else if (!on) fx.splice(fx.indexOf(flip), 1);
    } else if (k === 0) base = o; else parts[k] = o;
    fx = p.fixes.filter(function (f) { return fx.indexOf(f) >= 0; });
    parts[0] = [base].concat(fx).join(' + ');
    if (!p.has[parts.join(', ')] && !flip && k === 0) parts[0] = base;
    return parts.join(', ');
  }
  // A button's marker says what choosing it shows: a corner's, the case now shown at that corner; a case's,
  // that case at the corner now shown with the other choices as they are. Data without verdicts per case:
  // the scenario's own on the corners, none on the cases.
  function verdictOf(p, c, label) {
    var vs = p.data.corners[c] || [], i;
    for (i = 0; i < vs.length; i++) if (vs[i].label === label) return vs[i].verdict || null;
    return null;
  }
  function word(p, v) { return (p.says || {})[v] || WORD[v] || v; }
  function mark(p, b, name, v) {
    var d = b.querySelector('.dot');
    d.className = 'dot ' + (v || 'clean');
    d.hidden = !v;
    b.title = name + (v ? ': ' + word(p, v) : '');
  }
  function marks(p) {
    var now = view(p).label;
    p.cg.querySelectorAll('button').forEach(function (b) {
      var c = b.getAttribute('data-c'), k;
      for (k = 0; k < CORNERS.length; k++) if (CORNERS[k][0] === c) break;
      mark(p, b, CORNERS[k][2], verdictOf(p, c, now) || p.verdicts[c] || 'clean');
    });
    p.vgs.forEach(function (g) {
      g.querySelectorAll('button').forEach(function (b) {
        var o = b.getAttribute('data-v'), label = g.glDim < 0 ? o : swap(p, g.glDim, o);
        mark(p, b, label, verdictOf(p, corner, label));
      });
    });
    // a fix's switch: the case with it on, the rest as it is; the drawing shows the fixes that are on
    var fx = now.split(', ')[0].split(' + ').slice(1), sc = p.box.closest('.gl-sc');
    if (p.tg) p.tg.querySelectorAll('button').forEach(function (b) {
      var f = b.getAttribute('data-f'), label = swap(p, 0, null, f, true);
      b.setAttribute('aria-pressed', fx.indexOf(f) >= 0 ? 'true' : 'false');
      b.disabled = !p.has[label];
      mark(p, b, label, p.has[label] ? verdictOf(p, corner, label) : null);
      if (b.disabled) b.title = f + ': not with ' + now.split(', ')[0].split(' + ')[0];
    });
    if (sc) sc.querySelectorAll('.gl-circ [data-fix]').forEach(function (g) {
      g.classList.toggle('on', fx.indexOf(g.getAttribute('data-fix')) >= 0);
    });
  }
  function radios(group, attr, value) {
    group.querySelectorAll('button').forEach(function (b) {
      var on = b.getAttribute(attr) === value;
      b.setAttribute('aria-checked', on ? 'true' : 'false');
      b.tabIndex = on ? 0 : -1;
    });
  }
  function keys(group, attr, pick) {
    group.addEventListener('click', function (ev) {
      var b = ev.target.closest('button');
      if (b) pick(b.getAttribute(attr));
    });
    group.addEventListener('keydown', function (ev) {
      var bs = Array.prototype.slice.call(group.querySelectorAll('button')), i = bs.indexOf(document.activeElement);
      var d = {ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1}[ev.key];
      if (i < 0 || !d) return;
      ev.preventDefault();
      var b = bs[(i + d + bs.length) % bs.length];
      pick(b.getAttribute(attr));
      b.focus();
    });
  }

  function build(p) {
    var d = p.data, box = p.box, lo = 0, hi = 1;
    box.textContent = '';
    p.view = d['default'];
    CORNERS.forEach(function (c) {
      (d.corners[c[0]] || []).forEach(function (v) {
        v.traces.forEach(function (tr) {
          tr.v.forEach(function (y) { if (y < lo) lo = y; if (y > hi) hi = y; });
        });
      });
    });
    p.y = [Math.floor(lo * 2 - 0.2) / 2, Math.ceil(hi * 2 + 0.2) / 2];
    var ctl = el('div', {'class': 'gl-ctl'});
    p.cg = el('div', {'class': 'seg', role: 'radiogroup', 'aria-label': 'Process corner'});
    CORNERS.forEach(function (c) {
      if (!d.corners[c[0]]) return;
      var b = el('button', {type: 'button', role: 'radio', 'data-c': c[0]});
      b.appendChild(el('i', {'class': 'dot'}));
      b.appendChild(document.createTextNode(c[1]));
      p.cg.appendChild(b);
    });
    keys(p.cg, 'data-c', setCorner);
    ctl.appendChild(p.cg);
    // The cases: one group of buttons, or, when their labels are every combination of a few choices
    // ("this chip, 2 pF", "NMOS Z80, 2 pF", ...), a group a choice, picked independently. A first choice of the
    // form "this chip + a fix + another" is a base and fixes: the bases a group, the fixes switches beside it,
    // each on or off by itself (a switch whose combination was not simulated is disabled).
    var vs = views(p), parts = vs.map(function (v) { return v.label.split(', '); }), dims = [];
    var n = parts.length ? parts[0].length : 0, full = parts.every(function (q) { return q.length === n; });
    for (var k = 0; full && k < n; k++) {
      dims.push([]);
      parts.forEach(function (q) { if (dims[k].indexOf(q[k]) < 0) dims[k].push(q[k]); });
    }
    full = full && dims.reduce(function (a, o) { return a * o.length; }, 1) === vs.length;
    p.fixes = [];
    if (full) dims[0].forEach(function (o) { o.split(' + ').slice(1).forEach(function (f) { if (p.fixes.indexOf(f) < 0) p.fixes.push(f); }); });
    full = full && (n > 1 || p.fixes.length > 0);
    if (!full) p.fixes = [];
    if (p.fixes.length) dims[0] = dims[0].filter(function (o) { return o.indexOf(' + ') < 0; });
    p.has = {};
    vs.forEach(function (v) { p.has[v.label] = true; });
    var pick = function (label) { p.view = label; p.zoom = null; p.hover = null; legend(p); draw(p); };
    p.vgs = [];
    p.tg = null;
    if (vs.length > 1) {
      (full ? dims : [vs.map(function (v) { return v.label; })]).forEach(function (opts, k) {
        var g = el('div', {'class': 'seg', role: 'radiogroup', 'aria-label': full ? 'Case: ' + opts.join(' or ') : 'Case simulated'});
        opts.forEach(function (o) {
          var b = el('button', {type: 'button', role: 'radio', 'data-v': o});
          b.appendChild(el('i', {'class': 'dot', hidden: ''}));
          b.appendChild(document.createTextNode(o));
          g.appendChild(b);
        });
        g.glDim = full ? k : -1;
        keys(g, 'data-v', function (o) { pick(full ? swap(p, k, o) : o); });
        p.vgs.push(g);
        ctl.appendChild(g);
        if (k === 0 && p.fixes.length) {
          p.tg = el('div', {'class': 'seg tog', role: 'group', 'aria-label': 'Fixes to try'});
          p.tg.appendChild(el('span', {'class': 'lead'}, 'with'));
          p.fixes.forEach(function (f) {
            var b = el('button', {type: 'button', 'aria-pressed': 'false', 'data-f': f});
            b.appendChild(el('i', {'class': 'dot', hidden: ''}));
            b.appendChild(document.createTextNode(f));
            b.addEventListener('click', function () {
              var to = swap(p, 0, null, f);
              if (p.has[to]) pick(to);
            });
            p.tg.appendChild(b);
          });
          ctl.appendChild(p.tg);
        }
      });
    }
    p.reset = el('button', {type: 'button', 'class': 'gl-reset', hidden: ''}, 'Reset zoom');
    p.reset.addEventListener('click', function () { p.zoom = null; draw(p); });
    ctl.appendChild(p.reset);
    box.appendChild(ctl);
    p.lg = el('div', {'class': 'gl-legend'});
    box.appendChild(p.lg);
    p.wrap = el('div', {'class': 'gl-wrap'});
    p.svg = sv('svg', {'class': 'gl-svg', tabindex: '0', role: 'img'});
    p.tip = el('div', {'class': 'gl-tip', hidden: ''});
    p.wrap.appendChild(p.svg);
    p.wrap.appendChild(p.tip);
    box.appendChild(p.wrap);
    p.why = el('p', {'class': 'gl-why', hidden: ''});
    box.appendChild(p.why);
    box.appendChild(el('p', {'class': 'gl-hint'}, (p.fixes.length ? '"with": fixes to try, alone or together, each simulated; they are drawn under the circuit. ' : '') +
      'Dashed: the TTL levels, low under 0.8 V and high over 2.0 V. Drag along the plot to zoom.'));
    p.off = {};
    events(p);
    legend(p);
  }

  function legend(p) {
    p.lg.textContent = '';
    view(p).traces.forEach(function (tr) {
      var k = p.data.signals.indexOf(tr.name) + 1;
      var b = el('button', {type: 'button', 'aria-pressed': p.off[tr.name] ? 'false' : 'true'});
      var key = el('i', {'class': 'key'});
      key.style.background = 'var(--s' + k + ')';
      b.appendChild(key);
      b.appendChild(document.createTextNode(tr.name));
      b.addEventListener('click', function () { p.off[tr.name] = !p.off[tr.name]; legend(p); draw(p); });
      p.lg.appendChild(b);
    });
  }

  function draw(p) {
    var v = view(p), svg = p.svg, W = Math.max(260, Math.floor(p.wrap.clientWidth)), H = 250;
    var m = {l: 30, r: 40, t: 8, b: 22}, pw = W - m.l - m.r, ph = H - m.t - m.b, tmax = 0;
    p.w = W;
    p.dirty = false;
    radios(p.cg, 'data-c', corner);
    p.vgs.forEach(function (g) {
      radios(g, 'data-v', g.glDim < 0 ? v.label : g.glDim === 0 ? v.label.split(', ')[0].split(' + ')[0] : v.label.split(', ')[g.glDim]);
    });
    marks(p);
    p.reset.hidden = !p.zoom;
    v.traces.forEach(function (tr) { tmax = Math.max(tmax, tr.t[tr.t.length - 1]); });
    var x0 = p.zoom ? p.zoom[0] : 0, x1 = p.zoom ? p.zoom[1] : tmax, y0 = p.y[0], y1 = p.y[1];
    var X = function (t) { return m.l + (t - x0) / (x1 - x0) * pw; };
    var Y = function (u) { return m.t + (y1 - u) / (y1 - y0) * ph; };
    p.geo = {m: m, pw: pw, ph: ph, x0: x0, x1: x1, X: X, Y: Y, T: function (px) { return x0 + (px - m.l) / pw * (x1 - x0); }};
    svg.textContent = '';
    svg.setAttribute('viewBox', '0 0 ' + W + ' ' + H);
    svg.setAttribute('height', H);
    p.spans = spans(p, v);
    why(p, v);
    svg.setAttribute('aria-label', p.title + ': ' + v.label + ', ' + corner + ' corner. Waveforms over ' + fmt(x1 - x0) + ' ns.' +
      (v.marks && v.marks.length ? ' Goes wrong (' + word(p, v.verdict) + ') at ' + v.marks.map(function (k) {
        return k[1] > k[0] ? fmt(k[0]) + ' to ' + fmt(k[1]) : fmt(k[0]);
      }).join(', ') + ' ns.' : ''));
    var id = 'glc' + p.id, clip = sv('clipPath', {id: id}), u, t, s;
    clip.appendChild(sv('rect', {x: m.l, y: m.t - 2, width: pw, height: ph + 4}));
    svg.appendChild(clip);
    svg.appendChild(sv('rect', {'class': 'gl-band', x: m.l, y: Y(2.0), width: pw, height: Y(0.8) - Y(2.0)}));
    p.spans.forEach(function (k) {
      svg.appendChild(sv('rect', {'class': 'gl-mark ' + v.verdict, x: k[0].toFixed(1), y: m.t, width: (k[1] - k[0]).toFixed(1), height: ph}));
    });
    for (u = Math.ceil(y0); u <= y1; u++) {
      svg.appendChild(sv('line', {'class': 'gl-grid', x1: m.l, x2: m.l + pw, y1: Y(u), y2: Y(u)}));
      svg.appendChild(sv('text', {x: m.l - 6, y: Y(u) + 3.5, 'text-anchor': 'end'}, u === Math.floor(y1) ? u + ' V' : '' + u));
    }
    s = step(x1 - x0, Math.max(3, Math.floor(pw / 70)));
    for (t = Math.ceil(x0 / s) * s; t <= x1 + 1e-9; t += s) {
      svg.appendChild(sv('line', {'class': 'gl-grid', x1: X(t), x2: X(t), y1: m.t + ph, y2: m.t + ph + 4}));
      svg.appendChild(sv('text', {x: X(t), y: H - 6, 'text-anchor': 'middle'}, fmt(t) + (t + s > x1 + 1e-9 ? ' ns' : '')));
    }
    [[2.0, '2.0 V'], [0.8, '0.8 V']].forEach(function (r) {
      svg.appendChild(sv('line', {'class': 'gl-ref', x1: m.l, x2: m.l + pw, y1: Y(r[0]), y2: Y(r[0])}));
      svg.appendChild(sv('text', {x: m.l + pw + 5, y: Y(r[0]) + 3.5}, r[1]));
    });
    var g = sv('g', {'clip-path': 'url(#' + id + ')'});
    v.traces.forEach(function (tr) {
      if (p.off[tr.name]) return;
      var pts = [], i;
      for (i = 0; i < tr.t.length; i++) pts.push(X(tr.t[i]).toFixed(1) + ',' + Y(tr.v[i]).toFixed(1));
      var line = sv('polyline', {'class': 'gl-line', points: pts.join(' ')});
      line.style.stroke = 'var(--s' + (p.data.signals.indexOf(tr.name) + 1) + ')';
      g.appendChild(line);
    });
    svg.appendChild(g);
    p.hg = sv('g', {'class': 'gl-hover'});
    svg.appendChild(p.hg);
    p.sel = sv('rect', {'class': 'gl-sel', y: m.t, height: ph, width: 0, visibility: 'hidden'});
    svg.appendChild(p.sel);
    hover(p);
  }

  function hover(p) {
    var g = p.geo, v = view(p), t = p.hover;
    p.hg.textContent = '';
    p.tip.textContent = '';
    if (t == null || t < g.x0 || t > g.x1) { p.tip.hidden = true; return; }
    var x = g.X(t), rows = 0;
    p.hg.appendChild(sv('line', {'class': 'gl-hair', x1: x, x2: x, y1: g.m.t, y2: g.m.t + g.ph}));
    p.tip.appendChild(el('div', {'class': 'h'}, fmt(t) + ' ns'));
    p.spans.forEach(function (k) {            // inside a shaded stretch: on which signal
      if (x < k[0] || x > k[1]) return;
      var on = [];
      k[2].forEach(function (q) { if (q[2] && on.indexOf(q[2]) < 0) on.push(q[2]); });
      var row = el('div', {'class': 'r'});
      row.appendChild(el('i', {'class': 'dot ' + v.verdict}));
      row.appendChild(el('span', null, 'shaded: ' + on.join(', ')));
      p.tip.appendChild(row);
    });
    v.traces.forEach(function (tr) {
      if (p.off[tr.name]) return;
      var u = at(tr, t), k = p.data.signals.indexOf(tr.name) + 1;
      if (u == null) return;
      var dot = sv('circle', {'class': 'gl-pt', cx: x, cy: g.Y(u), r: 4});
      dot.style.fill = 'var(--s' + k + ')';
      p.hg.appendChild(dot);
      var row = el('div', {'class': 'r'}), key = el('i', {'class': 'key'});
      key.style.background = 'var(--s' + k + ')';
      row.appendChild(key);
      row.appendChild(el('b', null, u.toFixed(2) + ' V'));
      row.appendChild(el('span', null, tr.name));
      p.tip.appendChild(row);
      rows++;
    });
    p.tip.hidden = !rows;
    if (rows) {
      var w = p.tip.offsetWidth, left = x + 12;
      if (left + w > p.w - 4) left = x - 12 - w;
      p.tip.style.left = Math.max(0, left) + 'px';
      p.tip.style.top = (g.m.t + 4) + 'px';
    }
  }

  function events(p) {
    var svg = p.svg, drag = null;
    function px(ev) { return ev.clientX - svg.getBoundingClientRect().left; }
    function inside(x) { var g = p.geo; return Math.min(g.m.l + g.pw, Math.max(g.m.l, x)); }
    svg.addEventListener('pointermove', function (ev) {
      if (!p.geo) return;
      var x = inside(px(ev));
      if (drag != null) {
        p.sel.setAttribute('x', Math.min(drag, x));
        p.sel.setAttribute('width', Math.abs(x - drag));
        p.sel.setAttribute('visibility', Math.abs(x - drag) > 6 ? 'visible' : 'hidden');
      }
      p.hover = p.geo.T(x);
      hover(p);
    });
    svg.addEventListener('pointerleave', function () { if (drag == null) { p.hover = null; hover(p); } });
    svg.addEventListener('pointerdown', function (ev) {
      if (ev.pointerType === 'touch' || ev.button !== 0 || !p.geo) return;
      drag = inside(px(ev));
      try { svg.setPointerCapture(ev.pointerId); } catch (e) {}
    });
    svg.addEventListener('pointerup', function (ev) {
      if (drag == null) return;
      var a = drag, b = inside(px(ev)), g = p.geo;
      drag = null;
      p.sel.setAttribute('visibility', 'hidden');
      if (Math.abs(b - a) > 6) { p.zoom = [g.T(Math.min(a, b)), g.T(Math.max(a, b))]; draw(p); }
    });
    svg.addEventListener('pointercancel', function () { drag = null; if (p.sel) p.sel.setAttribute('visibility', 'hidden'); });
    svg.addEventListener('dblclick', function () { if (p.zoom) { p.zoom = null; draw(p); } });
    svg.addEventListener('keydown', function (ev) {
      var g = p.geo, d = {ArrowRight: 1, ArrowLeft: -1}[ev.key];
      if (!g) return;
      if (ev.key === 'Escape') { p.hover = null; hover(p); return; }
      if (!d) return;
      ev.preventDefault();
      var t = p.hover == null ? (g.x0 + g.x1) / 2 : p.hover + d * (g.x1 - g.x0) / (ev.shiftKey ? 10 : 100);
      p.hover = Math.min(g.x1, Math.max(g.x0, t));
      hover(p);
    });
    svg.addEventListener('blur', function () { p.hover = null; hover(p); });
  }

  function setCorner(c) {
    corner = c;
    root.querySelectorAll('[data-gc]').forEach(function (n) { n.classList.toggle('sel', n.getAttribute('data-gc') === c); });
    plots.forEach(function (p) { p.dirty = true; });
    refresh();
  }

  function refresh() {
    root.querySelectorAll('.gl-plot[data-src]').forEach(function (box) {
      if (!box.offsetParent) return;                 // in a pane that is not shown
      var p = box.glPlot;
      if (!p) {
        p = box.glPlot = {box: box, id: ++uid, verdicts: {}, title: (box.closest('.gl-sc').querySelector('.gl-q strong') || {}).textContent || ''};
        try { p.verdicts = JSON.parse(box.getAttribute('data-verdicts') || '{}'); } catch (e) {}
        try { p.says = JSON.parse(box.getAttribute('data-says') || '{}'); } catch (e) {}
        plots.push(p);
        fetch(box.getAttribute('data-src')).then(function (r) {
          if (!r.ok) throw new Error(r.status);
          return r.json();
        }).then(function (d) {
          if (!d.corners || !d.signals) throw new Error('no waveforms');
          p.data = d;
          build(p);
          if (box.offsetParent) draw(p); else p.dirty = true;
        }).catch(function () { p.failed = true; });  // the static figure stays
        return;
      }
      if (p.data && (p.dirty || Math.abs(p.wrap.clientWidth - p.w) > 1)) draw(p);
    });
  }

  root.addEventListener('tabpick', refresh);
  if (window.ResizeObserver) new ResizeObserver(function () { window.requestAnimationFrame(refresh); }).observe(root);
  else window.addEventListener('resize', refresh);
  root.querySelectorAll('[data-gc]').forEach(function (n) { n.classList.toggle('sel', n.getAttribute('data-gc') === corner); });
  refresh();
})();
</script>'''


# the section bar's height as --navh (a CSS fallback covers no script)
NAV_JS = '''<script>
(function () {
  var nav = document.querySelector('.sitenav');
  if (!nav) return;
  function fit() { document.body.style.setProperty('--navh', nav.offsetHeight + 'px'); }
  fit();
  if (window.ResizeObserver) new ResizeObserver(fit).observe(nav);
  else window.addEventListener('resize', fit);
})();
</script>'''


def site(src, out):
    os.makedirs(out, exist_ok=True)
    ci_page(src, out)
    for f in glob.glob(os.path.join(src, 'rz80-*')):
        shutil.copy(f, out)
    boards, pdks = load(out)
    e = html.escape
    # the Targets run the site is built from: this run, or the one pages.yml names (SITE_RUN_ID, SITE_SHA)
    sha = os.environ.get('SITE_SHA') or os.environ.get('GITHUB_SHA', '')
    run_url = f"{SERVER}/{REPO}/actions/runs/{os.environ['SITE_RUN_ID']}" if os.environ.get('SITE_RUN_ID') else RUN_URL
    when = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')
    commit = f'<a href="{SERVER}/{REPO}/commit/{sha}">main @ {sha[:7]}</a>' if sha else 'main'
    run = f'<a href="{run_url}">Targets run</a>' if run_url else 'Targets run'

    chip_cards, core_cards = [], []
    for p in pdks:
        chip = bool(p.get('pads'))

        def picture(f, caption):
            img = (f'<a href="{f}"><img src="{f}" alt="{e(p["name"])}: {caption}" loading="lazy"></a>'
                   if f in p['files'] else '<div class="noimg">no picture</div>')
            return f'<figure>{img}<figcaption>{caption}</figcaption></figure>'
        facts = ''.join(f'<dt>{k}</dt><dd>{e(v)}</dd>' for k, v in asic_facts(p))

        def wide(f, caption):   # a logic analyser's view, under the three pictures
            if f not in p['files']:
                return ''
            return (f'<figure class="wide"><a href="{f}"><img src="{f}"{img_wh(os.path.join(out, f))} '
                    f'alt="{e(p["name"])}: {caption}" loading="lazy"></a><figcaption>{caption}</figcaption></figure>')

        def legend(title, table, counts):
            items = ''.join(f'<li><span class="swatch" style="background: rgb{colour}"></span>{e(name)}'
                            f' <span class="muted">{counts[name]:,}</span></li>'
                            for name, (_, colour) in table.items() if (counts or {}).get(name))
            return f'<div><h4>{title}</h4><ul class="legend">{items}</ul></div>' if items else ''
        second = (f"rz80-{p['pdk']}-power.png", 'clock and power') if chip else (f"rz80-{p['pdk']}-cells.png", 'cells by kind')
        links = [f'<a href="{f}"{" download" if f.endswith(".gds") else ""}>{label}</a>'
                 f' <span class="size">{size(os.path.join(out, f))}</span>'
                 for f, label in ((f"rz80-{p['pdk']}.gds", 'GDS'), (f"rz80-{p['pdk']}.png", 'layout'),
                                  (second[0], second[1].split()[0]), (f"rz80-{p['pdk']}-blocks.png", 'blocks'),
                                  (f"rz80-{p['pdk']}-pins.svg", 'pins'))
                 if f in p['files']]
        links.append(f'<a href="{p.get("readme") or readme_url("asic", p["pdk"])}">README</a>')
        if chip:   # the clock and power picture's legend: (colour, count) per entry
            power = {name: (None, tuple(colour)) for name, (colour, _) in (p.get('power') or {}).items()}
            second_legend = legend('Clock and power', power, {n: c for n, (_, c) in (p.get('power') or {}).items()})
        else:
            second_legend = legend('Cells by kind', CELL_KINDS, p.get('cells'))
        (chip_cards if chip else core_cards).append(f"""<article class="pdk">
<div class="pics">
{picture(f"rz80-{p['pdk']}.png", 'layout')}
{picture(*second)}
{picture(f"rz80-{p['pdk']}-blocks.png", 'cells by Z80 block')}
{wide(f"rz80-{p['pdk']}-pins.svg", 'its pins at transistor level (ngspice): power-up, RESET, a short program at 4 MHz')}
</div>
<div class="body">
<div><h3>{e(p['name'])}</h3><p class="muted">{e(p.get('pdk_variant') or '')} · {e(p.get('library') or '')}</p>
<dl>{facts}</dl><p class="links">{' · '.join(links)}</p></div>
{second_legend}
{legend('Cells by Z80 block', {PAD_BLOCK[0]: (None, PAD_BLOCK[1]), **BLOCKS}, p.get('blocks'))}
</div>
</article>""")

    rows = []
    for b in boards:
        cells = []
        for _, variant in VARIANTS:
            fs = [f for f in b['files'] if f.startswith(f"rz80-{b['board']}-{variant}.")]
            cells.append('<td>' + ('<br>'.join(f'<a href="{f}" download>.{f.rsplit(".", 1)[1]}</a>'
                                               f' <span class="size">{size(os.path.join(out, f))}</span>'
                                               for f in fs) or '–') + '</td>')
        rows.append(f"""<tr><td><strong>{e(b['name'])}</strong><br><span class="muted">{e(b['device'])}</span>
· <a href="{readme_url('fpga', b['board'])}">README</a></td>{''.join(cells)}</tr>""")

    at_transistor, on_boards, c_model = transistor(src, out), computers(src, out), cfast_bench(src, out)
    sections = [('asic', 'ASIC'), ('transistor', 'Transistor-level sim', at_transistor),
                ('boards', '8-bit computers', on_boards), ('core', 'Core'),
                ('fpga', 'FPGA'), ('cfast', 'C', c_model)]
    nav = '<span aria-hidden="true">|</span>'.join(f'<a href="#{i}">{name}</a>' for i, name, *there in sections
                                                   if all(there))

    page = f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>rz80 builds</title>
<style>
{SITE_CSS}</style>
<noscript><style>.tabpane[hidden] {{ display: block !important; }}</style></noscript>
</head>
<body class="withnav">
<main>
<h1>rz80 builds</h1>
<p class="muted">The Z80 core of <a href="{SERVER}/{REPO}">{e(REPO)}</a> on every ASIC PDK and FPGA board,
from the latest {run} on main where all of them passed: {commit}, published {when}.</p>
<nav class="sitenav" aria-label="Sections">{nav}</nav>

<h2 id="asic">ASIC chip layouts</h2>
<p class="muted">The core as a chip: z80_top, hardened on its own, as a hard macro in a ring of I/O pads,
each pin's pad on the side of the die where the Z80 has its own. The layout shows the metal stack, bottom
metal blue to top metal yellow; the clock and power picture the clock in green -- the CLK pad, every clock
wire and buffer -- over the power rings, stripes and rails (core supply red, ground blue; a split I/O
supply amber and teal) and the supply pads in their net's colour; the block map every cell by the Z80
block it was synthesized in. Where a chip has been simulated at transistor level -- its layout extracted
to transistors and wires and run in ngspice (<a href="{SERVER}/{REPO}/tree/main/asic/spice">asic/spice</a>)
-- its pins are shown under it as a logic analyser shows them.</p>
{chr(10).join(chip_cards) or '<p>none in this build</p>'}

{at_transistor}

{on_boards}

<h2 id="core">ASIC core layouts</h2>
<p class="muted">The bare core (no pad ring), RTL to GDS with LibreLane. The pictures are drawn from the GDS
and the DEF: the layout shows the cell rows and the metal stack, bottom metal blue to top metal yellow; the
two cell maps show every standard cell, coloured by kind and by the Z80 block it was synthesized in.</p>
{chr(10).join(core_cards) or '<p>none in this build</p>'}

<h2 id="fpga">FPGA bitstreams</h2>
<p class="muted">BASIC computer: NASCOM BASIC 4.7 on the board's serial console. Tiny BASIC: the same computer
with 1K Tiny BASIC. Chip: the board as a Z80 replacement, the bus on its pins. Each board's README says how to program it.</p>
<div class="scroll"><table>
<thead><tr><th>Board</th><th>BASIC computer</th><th>Tiny BASIC</th><th>Z80 chip replacement</th></tr></thead>
<tbody>
{chr(10).join(rows)}
</tbody>
</table></div>

{c_model}

<footer>Published by <a href="{SERVER}/{REPO}/blob/main/.github/workflows/pages.yml">pages.yml</a> after
<a href="{SERVER}/{REPO}/blob/main/.github/workflows/targets.yml">targets.yml</a> (every push to main and nightly)
or <a href="{SERVER}/{REPO}/blob/main/.github/workflows/transistor.yml">transistor.yml</a> (by hand). Every run, failed ones included, also keeps its bitstreams, GDS and logs
as artifacts on the <a href="{SERVER}/{REPO}/actions/workflows/targets.yml">Actions</a> tab for 14 days.</footer>
</main>
{TABS_JS}
{CIRCUITS_JS if on_boards else ''}
{NAV_JS}
</body>
</html>
"""
    open(os.path.join(out, 'index.html'), 'w').write(page)
    themed = theme_svgs(out)
    for p in ('index.html', os.path.join('transistor', 'index.html')):
        dark_pictures(os.path.join(out, p), out, themed)
    print(f'{out}/index.html: {len(pdks)} layouts, {len(boards)} boards')


def summary(src, url):
    _, pdks = load(src)
    url = url.rstrip('/') + '/'

    def picture(p, suffix):
        f = f"rz80-{p['pdk']}{suffix}.png"
        return f'[![{f}]({url}{f}?run={RUN_ID})]({url}{f})' if f in p['files'] else '–'

    def counts(p, key):
        return ', '.join(f'{n:,} {name}' for name, n in (p.get(key) or {}).items() if n)

    def facts(p):
        lines = [f'{k}: {v}' for k, v in asic_facts(p)]
        lines += [f'{label}: {counts(p, key)}' for key, label in (('cells', 'Cells'), ('blocks', 'Blocks')) if counts(p, key)]
        return '<br>'.join(lines)
    chips = [p for p in pdks if p.get('pads')]
    cores = [p for p in pdks if not p.get('pads')]
    print(f'## Layouts\n\nDrawn from each GDS and DEF, as on the [site]({url}) this run deployed.\n')
    for title, group, middle, note in (
            ('Chip layouts', chips, '-power', 'the metal stack; the clock (green: CLK pad, clock wires and '
             'buffers) over the power distribution (core supply red, ground blue, a split I/O supply amber '
             'and teal); every cell by Z80 block'),
            ('Core layouts', cores, '-cells', 'the cell rows and metal stack; every standard cell by kind '
             '(flip-flops orange, buffers and delays teal, other logic blue, fill/decap/tap dark); every cell '
             'by the Z80 block it was synthesized in (ALU red, register file yellow, decoder PLA purple, '
             'execute blue, address green, timing cyan, core sequencer pink, pin logic white, I/O pads grey)')):
        if not group:
            continue
        print(f'### {title}\n\n{note[0].upper() + note[1:]}.\n')
        print('| ' + ' | '.join(p['name'] for p in group) + ' |')
        print('|' + '---|' * len(group))
        for suffix in ('', middle, '-blocks'):
            print('| ' + ' | '.join(picture(p, suffix) for p in group) + ' |')
        print('| ' + ' | '.join(facts(p) for p in group) + ' |\n')

if __name__ == '__main__':
    cmd, args = (sys.argv[1], sys.argv[2:]) if len(sys.argv) > 1 else ('', [])
    commands = {'fpga': fpga, 'asic': asic, 'site': site, 'summary': summary}
    if cmd not in commands or len(args) != 2:
        sys.exit(__doc__)
    commands[cmd](*args)

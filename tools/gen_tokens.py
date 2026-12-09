#!/usr/bin/env python3
"""Compile packages/design-tokens/tokens.json into CSS, ArkTS, and Flutter Dart artifacts.

Usage:
  python tools/gen_tokens.py          # Generate/update all target files
  python tools/gen_tokens.py --check  # Verify generated files match tokens.json (CI gate)
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOKENS_JSON = ROOT / "packages" / "design-tokens" / "tokens.json"
OUT_DIR = ROOT / "packages" / "design-tokens" / "generated"

_HEX6_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")
_PALETTE_COLOR_FIELDS = ("accent", "accent2", "ink", "soft", "onAccent", "bgRaised", "card", "cardHi")


def validate_palette_hexes(data: dict) -> None:
    """P2-3: Assert every palette color is strictly 6-digit #RRGGBB to prevent CSS vs ArkTS/Dart alpha inversion."""
    for p in data.get("palettes") or []:
        key = p.get("key", "?")
        for field in _PALETTE_COLOR_FIELDS:
            val = str(p.get(field) or "")
            if not _HEX6_RE.match(val):
                raise ValueError(
                    f"Palette {key!r}.{field}={val!r} must be 6-digit #RRGGBB (prevents 8-digit #AARRGGBB/#RRGGBBAA mismatch)"
                )


def hex_to_dart(hex_color: str) -> str:
    h = hex_color.lstrip("#").upper()
    if len(h) == 6:
        return f"Color(0xFF{h})"
    if len(h) == 8:
        return f"Color(0x{h})"
    raise ValueError(f"Unsupported hex color: {hex_color}")


def hex_to_rgb_tuple(hex_color: str) -> str:
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return f"{r}, {g}, {b}"


def build_css(data: dict) -> str:
    validate_palette_hexes(data)
    c = data["colors"]
    r = data["radii"]
    s = data["spacing"]
    t = data["typography"]
    l = data["layout"]
    m = data["motion"]
    el = data["edgeLight"]
    default_key = data["defaultTheme"]
    default_pal = next(p for p in data["palettes"] if p["key"] == default_key)

    lines = [
        "/* AUTO-GENERATED from packages/design-tokens/tokens.json — DO NOT EDIT MANUALLY. */",
        ":root,",
        f'[data-theme="{default_key}"] {{',
        f'  --bg-root: {c["bgRoot"]};',
        f'  --bg-raised: {default_pal["bgRaised"]};',
        f'  --card: {default_pal["card"]};',
        f'  --card-hi: {default_pal["cardHi"]};',
        f'  --text-primary: {c["textPrimary"]};',
        f'  --text-dim: {c["textDim"]};',
        f'  --text-faint: {c["textFaint"]};',
        f'  --tab-idle: {c["tabIdle"]};',
        f'  --danger: {c["danger"]};',
        f'  --gold: {c["gold"]};',
        f'  --stroke: {c["strokeCss"]};',
        f'  --stroke-hi: {c["strokeHiCss"]};',
        f'  --accent: {default_pal["accent"]};',
        f'  --accent-rgb: {hex_to_rgb_tuple(default_pal["accent"])};',
        f'  --accent2: {default_pal["accent2"]};',
        f'  --accent-ink: {default_pal["ink"]};',
        f'  --accent-soft: {default_pal["soft"]};',
        f'  --on-accent: {default_pal["onAccent"]};',
        f'  --radius: {r["default"]}px;',
        f'  --r-card: {r["card"]}px;',
        f'  --r-img: {r["image"]}px;',
        f'  --r-pill: {r["pill"]}px;',
        f'  --r-capsule: {r["capsule"]}px;',
        f'  --g-xs: {s["xs"]}px;',
        f'  --g-s: {s["s"]}px;',
        f'  --g-m: {s["m"]}px;',
        f'  --g-l: {s["l"]}px;',
        f'  --g-xl: {s["xl"]}px;',
        f'  --page-pad: {s["pagePad"]}px;',
        f'  --bottom-safe: {s["bottomSafe"]}px;',
        f'  --t-title: {t["title"]}px;',
        f'  --t-body: {t["body"]}px;',
        f'  --t-meta: {t["meta"]}px;',
        f'  --poster-w: {l["posterW"]}px;',
        f'  --poster-h: {l["posterH"]}px;',
        f'  --hero-h: {l["heroH"]}px;',
        f'  --ambient-ms: {m["ambientTransitionMs"]}ms;',
        f'  --cta-angle: {m["ctaGradientAngleDeg"]}deg;',
        f'  --edgelight-sheen: {el["sheen"]};',
        f'  --edgelight-bloom: {el["bloom"]};',
        f'  --edgelight-bloom-w: {el["bloomWidth"]}px;',
        f'  --edgelight-dark: {el["darkSectionAlpha"]};',
        f'  --edgelight-ring: {el["ring"]};',
        "}",
        "",
    ]

    for pal in data["palettes"]:
        if pal["key"] == default_key:
            continue
        lines.extend([
            f'[data-theme="{pal["key"]}"] {{',
            f'  --bg-raised: {pal["bgRaised"]};',
            f'  --card: {pal["card"]};',
            f'  --card-hi: {pal["cardHi"]};',
            f'  --accent: {pal["accent"]};',
            f'  --accent-rgb: {hex_to_rgb_tuple(pal["accent"])};',
            f'  --accent2: {pal["accent2"]};',
            f'  --accent-ink: {pal["ink"]};',
            f'  --accent-soft: {pal["soft"]};',
            f'  --on-accent: {pal["onAccent"]};',
            "}",
            "",
        ])

    lines.extend([
        "/* Four-layer optical EdgeLight surface helper */",
        ".avera-edge-light {",
        "  position: relative;",
        "  border: 1px solid rgba(255, 255, 255, var(--edgelight-ring));",
        "  box-shadow:",
        "    inset 0 1px 0 rgba(255, 255, 255, var(--edgelight-sheen)),",
        "    inset 0 0 0 1px rgba(0, 0, 0, var(--edgelight-dark)),",
        "    inset 0 0 0 var(--edgelight-bloom-w) rgba(255, 255, 255, var(--edgelight-bloom));",
        "}",
        "",
        ".avera-cta-primary {",
        "  background: linear-gradient(var(--cta-angle), var(--accent), var(--accent2));",
        "  color: var(--on-accent);",
        "  box-shadow: 0 8px 24px rgba(var(--accent-rgb), 0.30);",
        "}",
        "",
    ])
    return "\n".join(lines)


def build_arkts(data: dict) -> str:
    c = data["colors"]
    r = data["radii"]
    s = data["spacing"]
    t = data["typography"]
    l = data["layout"]
    m = data["motion"]
    el = data["edgeLight"]
    default_key = data["defaultTheme"]

    pal_blocks = []
    for p in data["palettes"]:
        pal_blocks.append(
            "  {\n"
            f"    key: '{p['key']}', name: '{p['name']}', hint: '{p['hint']}',\n"
            f"    accent: '{p['accent']}', accent2: '{p['accent2']}', ink: '{p['ink']}', "
            f"soft: '{p['soft']}', onAccent: '{p['onAccent']}',\n"
            f"    bgRaised: '{p['bgRaised']}', card: '{p['card']}', cardHi: '{p['cardHi']}'\n"
            "  }"
        )

    return (
        "// AUTO-GENERATED from packages/design-tokens/tokens.json — DO NOT EDIT MANUALLY.\n\n"
        "export interface AveraThemePalette {\n"
        "  key: string;\n"
        "  name: string;\n"
        "  hint: string;\n"
        "  accent: string;\n"
        "  accent2: string;\n"
        "  ink: string;\n"
        "  soft: string;\n"
        "  onAccent: string;\n"
        "  bgRaised: string;\n"
        "  card: string;\n"
        "  cardHi: string;\n"
        "}\n\n"
        f"export const DEFAULT_THEME_KEY: string = '{default_key}';\n\n"
        "export const AVERA_PALETTES: AveraThemePalette[] = [\n"
        + ",\n".join(pal_blocks)
        + "\n];\n\n"
        "export class AveraTokens {\n"
        f"  static readonly BG: string = '{c['bgRoot']}';\n"
        f"  static readonly TEXT: string = '{c['textPrimary']}';\n"
        f"  static readonly TEXT_DIM: string = '{c['textDim']}';\n"
        f"  static readonly TEXT_FAINT: string = '{c['textFaint']}';\n"
        f"  static readonly TAB_IDLE: string = '{c['tabIdle']}';\n"
        f"  static readonly DANGER: string = '{c['danger']}';\n"
        f"  static readonly GOLD: string = '{c['gold']}';\n"
        f"  static readonly STROKE: string = '{c['stroke']}';\n"
        f"  static readonly STROKE_HI: string = '{c['strokeHi']}';\n"
        f"  static readonly RADIUS: number = {r['default']};\n"
        f"  static readonly R_CARD: number = {r['card']};\n"
        f"  static readonly R_IMG: number = {r['image']};\n"
        f"  static readonly R_PILL: number = {r['pill']};\n"
        f"  static readonly R_CAPSULE: number = {r['capsule']};\n"
        f"  static readonly G_XS: number = {s['xs']};\n"
        f"  static readonly G_S: number = {s['s']};\n"
        f"  static readonly G_M: number = {s['m']};\n"
        f"  static readonly G_L: number = {s['l']};\n"
        f"  static readonly G_XL: number = {s['xl']};\n"
        f"  static readonly PAGE_PAD: number = {s['pagePad']};\n"
        f"  static readonly BOTTOM_SAFE: number = {s['bottomSafe']};\n"
        f"  static readonly T_TITLE: number = {t['title']};\n"
        f"  static readonly T_BODY: number = {t['body']};\n"
        f"  static readonly T_META: number = {t['meta']};\n"
        f"  static readonly POSTER_W: number = {l['posterW']};\n"
        f"  static readonly POSTER_H: number = {l['posterH']};\n"
        f"  static readonly HERO_H: number = {l['heroH']};\n"
        f"  static readonly AMBIENT_MS: number = {m['ambientTransitionMs']};\n"
        f"  static readonly CTA_ANGLE: number = {m['ctaGradientAngleDeg']};\n"
        f"  static readonly EDGE_SHEEN: number = {el['sheen']};\n"
        f"  static readonly EDGE_BLOOM: number = {el['bloom']};\n"
        f"  static readonly EDGE_BLOOM_W: number = {el['bloomWidth']};\n"
        f"  static readonly EDGE_DARK: number = {el['darkSectionAlpha']};\n"
        f"  static readonly EDGE_DARK_W: number = {el['darkSectionWidth']};\n"
        f"  static readonly EDGE_RING: number = {el['ring']};\n"
        f"  static readonly EDGE_RING_W: number = {el['ringWidth']};\n"
        "}\n"
    )


def build_dart(data: dict) -> str:
    c = data["colors"]
    r = data["radii"]
    s = data["spacing"]
    t = data["typography"]
    l = data["layout"]
    m = data["motion"]
    el = data["edgeLight"]
    default_key = data["defaultTheme"]

    pal_entries = []
    for p in data["palettes"]:
        pal_entries.append(
            "  AveraPalette(\n"
            f"    key: '{p['key']}',\n"
            f"    name: '{p['name']}',\n"
            f"    hint: '{p['hint']}',\n"
            f"    accent: {hex_to_dart(p['accent'])},\n"
            f"    accent2: {hex_to_dart(p['accent2'])},\n"
            f"    ink: {hex_to_dart(p['ink'])},\n"
            f"    soft: {hex_to_dart(p['soft'])},\n"
            f"    onAccent: {hex_to_dart(p['onAccent'])},\n"
            f"    bgRaised: {hex_to_dart(p['bgRaised'])},\n"
            f"    card: {hex_to_dart(p['card'])},\n"
            f"    cardHi: {hex_to_dart(p['cardHi'])},\n"
            "  )"
        )

    return (
        "// AUTO-GENERATED from packages/design-tokens/tokens.json — DO NOT EDIT MANUALLY.\n"
        "import 'package:flutter/material.dart';\n\n"
        "class AveraPalette {\n"
        "  const AveraPalette({\n"
        "    required this.key,\n"
        "    required this.name,\n"
        "    required this.hint,\n"
        "    required this.accent,\n"
        "    required this.accent2,\n"
        "    required this.ink,\n"
        "    required this.soft,\n"
        "    required this.onAccent,\n"
        "    required this.bgRaised,\n"
        "    required this.card,\n"
        "    required this.cardHi,\n"
        "  });\n\n"
        "  final String key;\n"
        "  final String name;\n"
        "  final String hint;\n"
        "  final Color accent;\n"
        "  final Color accent2;\n"
        "  final Color ink;\n"
        "  final Color soft;\n"
        "  final Color onAccent;\n"
        "  final Color bgRaised;\n"
        "  final Color card;\n"
        "  final Color cardHi;\n"
        "}\n\n"
        "class AveraTokens {\n"
        f"  static const String defaultThemeKey = '{default_key}';\n"
        f"  static const Color bgRoot = {hex_to_dart(c['bgRoot'])};\n"
        f"  static const Color textPrimary = {hex_to_dart(c['textPrimary'])};\n"
        f"  static const Color textDim = {hex_to_dart(c['textDim'])};\n"
        f"  static const Color textFaint = {hex_to_dart(c['textFaint'])};\n"
        f"  static const Color tabIdle = {hex_to_dart(c['tabIdle'])};\n"
        f"  static const Color danger = {hex_to_dart(c['danger'])};\n"
        f"  static const Color gold = {hex_to_dart(c['gold'])};\n"
        f"  static const Color stroke = {hex_to_dart(c['stroke'])};\n"
        f"  static const Color strokeHi = {hex_to_dart(c['strokeHi'])};\n\n"
        f"  static const double rDefault = {r['default']}.0;\n"
        f"  static const double rCard = {r['card']}.0;\n"
        f"  static const double rImg = {r['image']}.0;\n"
        f"  static const double rPill = {r['pill']}.0;\n"
        f"  static const double rCapsule = {r['capsule']}.0;\n\n"
        f"  static const double gXs = {s['xs']}.0;\n"
        f"  static const double gS = {s['s']}.0;\n"
        f"  static const double gM = {s['m']}.0;\n"
        f"  static const double gL = {s['l']}.0;\n"
        f"  static const double gXl = {s['xl']}.0;\n"
        f"  static const double pagePad = {s['pagePad']}.0;\n"
        f"  static const double bottomSafe = {s['bottomSafe']}.0;\n\n"
        f"  static const double tTitle = {t['title']}.0;\n"
        f"  static const double tBody = {t['body']}.0;\n"
        f"  static const double tMeta = {t['meta']}.0;\n\n"
        f"  static const double posterW = {l['posterW']}.0;\n"
        f"  static const double posterH = {l['posterH']}.0;\n"
        f"  static const double heroH = {l['heroH']}.0;\n\n"
        f"  static const int ambientTransitionMs = {m['ambientTransitionMs']};\n"
        f"  static const double ctaGradientAngleDeg = {m['ctaGradientAngleDeg']}.0;\n\n"
        f"  static const double edgeSheen = {el['sheen']};\n"
        f"  static const double edgeBloom = {el['bloom']};\n"
        f"  static const double edgeBloomW = {el['bloomWidth']}.0;\n"
        f"  static const double edgeDark = {el['darkSectionAlpha']};\n"
        f"  static const double edgeDarkW = {el['darkSectionWidth']}.0;\n"
        f"  static const double edgeRing = {el['ring']};\n"
        f"  static const double edgeRingW = {el['ringWidth']}.0;\n\n"
        "  static const List<AveraPalette> palettes = <AveraPalette>[\n"
        + ",\n".join(pal_entries)
        + ",\n  ];\n\n"
        "  static AveraPalette paletteOf(String key) {\n"
        "    for (final p in palettes) {\n"
        "      if (p.key == key) return p;\n"
        "    }\n"
        "    return palettes.first;\n"
        "  }\n"
        "}\n"
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate cross-platform AVera design tokens")
    parser.add_argument("--check", action="store_true", help="Check if generated files are up to date")
    args = parser.parse_args()

    data = json.loads(TOKENS_JSON.read_text(encoding="utf-8"))
    targets = {
        OUT_DIR / "tokens.css": build_css(data),
        OUT_DIR / "ThemeTokens.ets": build_arkts(data),
        OUT_DIR / "avera_tokens.dart": build_dart(data),
    }

    if args.check:
        stale: list[str] = []
        for path, expected in targets.items():
            if not path.exists() or path.read_text(encoding="utf-8") != expected:
                stale.append(str(path.relative_to(ROOT)))
        if stale:
            print("[Token Gate] Stale or missing generated token files:", file=sys.stderr)
            for s in stale:
                print(f"  - {s}", file=sys.stderr)
            print("Run `python tools/gen_tokens.py` to regenerate.", file=sys.stderr)
            return 1
        print("[Token Gate] OK (CSS / ArkTS / Dart in sync)")
        return 0

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for path, content in targets.items():
        path.write_text(content, encoding="utf-8", newline="\n")
        print(f"Generated {path.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

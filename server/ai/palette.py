"""Dynamic Ambient Glass: <3ms OKLCH 4-Color Palette Extractor (DESIGN_AI_EXPERIENCE.md §3)."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PIL import Image

from server.db.connection import DatabaseManager, utc_now_iso
from server.media.cloud_guard import get_cloud_mount_scope, is_path_on_cloud_mount

DEFAULT_PALETTE: dict[str, str] = {
    "dominant": "#D95382",
    "secondary": "#F28CB0",
    "muted_bg": "#161215",
    "glow": "#FF9EBF",
    "on_dominant": "#FFFFFF",
}


def _srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def _linear_to_srgb(c: float) -> float:
    c = max(0.0, min(1.0, c))
    return 12.92 * c if c <= 0.0031308 else 1.055 * (c ** (1.0 / 2.4)) - 0.055


def rgb_to_oklch(r: int, g: int, b: int) -> tuple[float, float, float]:
    """Convert 8-bit sRGB to perceptual OKLCH (L in [0,1], C >= 0, H in degrees [0,360))."""
    rl, gl, bl = _srgb_to_linear(r / 255.0), _srgb_to_linear(g / 255.0), _srgb_to_linear(b / 255.0)
    l_ = 0.4122214708 * rl + 0.5363325363 * gl + 0.0514459929 * bl
    m_ = 0.2119034982 * rl + 0.6806995451 * gl + 0.1073969566 * bl
    s_ = 0.0883024619 * rl + 0.2817188376 * gl + 0.6299787005 * bl

    l_c = math.copysign(abs(l_) ** (1.0 / 3.0), l_)
    m_c = math.copysign(abs(m_) ** (1.0 / 3.0), m_)
    s_c = math.copysign(abs(s_) ** (1.0 / 3.0), s_)

    L = 0.2104542553 * l_c + 0.7936177850 * m_c - 0.0040720468 * s_c
    a = 1.9779984951 * l_c - 2.4285922050 * m_c + 0.4505937099 * s_c
    b_ = 0.0259040371 * l_c + 0.7827717662 * m_c - 0.8086757660 * s_c

    C = math.sqrt(a * a + b_ * b_)
    H = math.degrees(math.atan2(b_, a)) % 360.0
    return L, C, H


def oklch_to_rgb(L: float, C: float, H_deg: float) -> tuple[int, int, int]:
    """Convert OKLCH back to clamped 8-bit sRGB."""
    h_rad = math.radians(H_deg)
    a = C * math.cos(h_rad)
    b_ = C * math.sin(h_rad)

    l_c = L + 0.3963377774 * a + 0.2158037573 * b_
    m_c = L - 0.1055613458 * a - 0.0638541728 * b_
    s_c = L - 0.0894841775 * a - 1.2914855480 * b_

    l_ = l_c ** 3
    m_ = m_c ** 3
    s_ = s_c ** 3

    rl = +4.0767416621 * l_ - 3.3077115913 * m_ + 0.2309699292 * s_
    gl = -1.2684380046 * l_ + 2.6097574011 * m_ - 0.3413193965 * s_
    bl = -0.0041960863 * l_ - 0.7034186147 * m_ + 1.7076147010 * s_

    return (
        int(round(_linear_to_srgb(rl) * 255)),
        int(round(_linear_to_srgb(gl) * 255)),
        int(round(_linear_to_srgb(bl) * 255)),
    )


def _rgb_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


def _wcag_on_color(rgb: tuple[int, int, int]) -> str:
    """Choose #FFFFFF or #0B0B0F for maximum WCAG 2.1 contrast ratio against `rgb`."""
    r, g, b = (_srgb_to_linear(c / 255.0) for c in rgb)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    contrast_white = (1.0 + 0.05) / (lum + 0.05)
    contrast_dark = (lum + 0.05) / (0.003 + 0.05)
    return "#FFFFFF" if contrast_white >= contrast_dark else "#0B0B0F"


def extract_oklch_palette(image_paths: list[Path]) -> dict[str, str]:
    """Extract cinematic 4-color Dynamic Ambient Glass palette via FASTOCTREE + OKLCH (<3ms)."""
    candidates: list[tuple[float, float, float, float]] = []  # (score, L, C, H)

    for p in image_paths[:4]:
        if not p.is_file():
            continue
        try:
            with Image.open(p) as im:
                small = im.convert("RGB")
                small.thumbnail((72, 72), Image.Resampling.BILINEAR)
                q = small.quantize(colors=8, method=Image.Quantize.FASTOCTREE)
                pal = q.getpalette() or []
                counts = q.getcolors() or []
                total_px = sum(cnt for cnt, _ in counts) or 1
                for cnt, idx in counts:
                    base = idx * 3
                    if base + 2 >= len(pal):
                        continue
                    r, g, b = pal[base], pal[base + 1], pal[base + 2]
                    L, C, H = rgb_to_oklch(r, g, b)
                    # Reject near-white ad backgrounds, near-black borders, and muddy grays
                    if L > 0.90 or L < 0.14 or C < 0.035:
                        continue
                    weight = (cnt / float(total_px)) * (0.45 + C * 4.5) * (1.0 - abs(L - 0.56))
                    candidates.append((weight, L, C, H))
        except Exception:
            continue

    if not candidates:
        return dict(DEFAULT_PALETTE)

    candidates.sort(key=lambda x: -x[0])
    _, L1, C1, H1 = candidates[0]

    # Pick a distinct secondary hue (>= 28 degrees away) or synthesize analogous accent
    H2 = (H1 + 32.0) % 360.0
    C2 = max(0.08, min(0.16, C1 * 0.9))
    for _, _L, C_c, H_c in candidates[1:]:
        diff = abs(((H_c - H1 + 180.0) % 360.0) - 180.0)
        if diff >= 28.0:
            H2 = H_c
            C2 = max(0.08, min(0.16, C_c))
            break

    # Map into low-glare obsidian-compatible cinematic OKLCH ranges
    dom_rgb = oklch_to_rgb(min(0.66, max(0.50, L1)), min(0.17, max(0.09, C1)), H1)
    sec_rgb = oklch_to_rgb(0.70, C2, H2)
    muted_rgb = oklch_to_rgb(0.19, min(0.045, C1 * 0.35), H1)
    glow_rgb = oklch_to_rgb(0.79, min(0.15, max(0.08, C1 * 0.85)), H1)

    return {
        "dominant": _rgb_hex(dom_rgb),
        "secondary": _rgb_hex(sec_rgb),
        "muted_bg": _rgb_hex(muted_rgb),
        "glow": _rgb_hex(glow_rgb),
        "on_dominant": _wcag_on_color(dom_rgb),
    }


def classify_palette_mood(dominant_hex: str) -> str:
    """Classify a palette's hex into warm / cool / neon / rose mood for visual/smart filtering."""
    hx = (dominant_hex or "").lstrip("#")
    if len(hx) != 6:
        return "rose"
    try:
        r, g, b = int(hx[0:2], 16), int(hx[2:4], 16), int(hx[4:6], 16)
    except ValueError:
        return "rose"
    _L, C, H = rgb_to_oklch(r, g, b)
    if C < 0.04:
        return "mono"
    if 25 <= H <= 115:
        return "warm"
    if 115 < H <= 255:
        return "cool"
    if 255 < H <= 325:
        return "neon"
    return "rose"


class PaletteService:
    """Extracts, caches, and batch-warms OKLCH palettes in user.db.media_palettes."""

    def __init__(
        self,
        db: DatabaseManager,
        *,
        assets_dir: Path | None = None,
        local_resolver: Any = None,
    ) -> None:
        self.db = db
        self.assets_dir = Path(assets_dir) if assets_dir else None
        self.local_resolver = local_resolver

    def _resolve_img_path(self, raw: str) -> Path | None:
        s = str(raw or "").strip()
        if not s or s.startswith(("http://", "https://")):
            return None
        if callable(self.local_resolver):
            try:
                p = Path(self.local_resolver(s))
                if p.is_file():
                    return p
            except Exception:
                pass
        p = Path(s)
        if p.is_file():
            return p
        if self.assets_dir:
            rel = self.assets_dir / s.lstrip("/\\")
            if rel.is_file():
                return rel
        return None

    def get_or_extract(self, canonical_key: str, *, force: bool = False) -> dict[str, Any]:
        if not force:
            with self.db.user_db() as uconn:
                row = uconn.execute(
                    "SELECT dominant, secondary, muted_bg, glow, on_dominant, updated_at "
                    "FROM media_palettes WHERE canonical_key = ?",
                    (canonical_key,),
                ).fetchone()
            if row:
                d = dict(row)
                d["mood"] = classify_palette_mood(d["dominant"])
                d["cached"] = True
                return d

        img_paths: list[Path] = []
        with self.db.catalog_db() as cconn:
            it = cconn.execute(
                "SELECT poster_path, fanart_path FROM catalog_items WHERE canonical_key = ?",
                (canonical_key,),
            ).fetchone()
        if it:
            _cloud_keys, cloud_roots = get_cloud_mount_scope(self.db)
            for raw in (it["poster_path"], it["fanart_path"]):
                if raw and not str(raw).startswith(("http://", "https://")):
                    # Anti-ban guard: NEVER pull raw poster/fanart bytes directly from a cloud FUSE mount during warmup
                    if is_path_on_cloud_mount(str(raw), cloud_roots):
                        continue
                    p = self._resolve_img_path(str(raw))
                    if p is not None:
                        img_paths.append(p)

        if not img_paths:
            # Do NOT poison media_palettes with fallback DEFAULT_PALETTE when image isn't local yet
            return {
                **DEFAULT_PALETTE,
                "mood": classify_palette_mood(DEFAULT_PALETTE["dominant"]),
                "updated_at": "",
                "cached": False,
            }

        pal = extract_oklch_palette(img_paths)
        now = utc_now_iso()
        with self.db.user_db() as uconn:
            uconn.execute(
                "INSERT INTO media_palettes(canonical_key, dominant, secondary, muted_bg, glow, on_dominant, updated_at) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(canonical_key) DO UPDATE SET dominant=excluded.dominant, secondary=excluded.secondary, "
                "muted_bg=excluded.muted_bg, glow=excluded.glow, on_dominant=excluded.on_dominant, updated_at=excluded.updated_at",
                (
                    canonical_key,
                    pal["dominant"],
                    pal["secondary"],
                    pal["muted_bg"],
                    pal["glow"],
                    pal["on_dominant"],
                    now,
                ),
            )
        return {**pal, "mood": classify_palette_mood(pal["dominant"]), "updated_at": now, "cached": False}

    def warm_missing(self, limit: int = 50) -> dict[str, Any]:
        with self.db.user_db() as uconn:
            existing = {r[0] for r in uconn.execute("SELECT canonical_key FROM media_palettes").fetchall()}
        with self.db.catalog_db() as cconn:
            rows = cconn.execute(
                "SELECT canonical_key, poster_path, fanart_path FROM catalog_items "
                "WHERE poster_path != '' OR fanart_path != '' ORDER BY id DESC LIMIT ?",
                (limit * 2,),
            ).fetchall()
        warmed = 0
        for r in rows:
            if warmed >= limit:
                break
            ck = r["canonical_key"]
            if ck in existing:
                continue
            self.get_or_extract(ck, force=True)
            warmed += 1
        return {"ok": True, "warmed": warmed}

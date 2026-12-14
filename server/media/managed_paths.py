"""Resolve AVera-generated artwork in a moved copy without rewriting the catalog."""
from __future__ import annotations

import re
import stat
from pathlib import Path

from server.db.connection import DatabaseManager

# Earlier portable copies stored absolute paths. Do not do a basename search:
# a user's film, NFO artwork, or export may have the same filename.
_GENERATED = re.compile(
    r"frame_posters/(?:v3_frame_[a-f0-9]{16}|v4_prev_item_\d+_[0-5])\.webp"
    r"|posters/(?:v3_(?:temp_)?poster_[a-f0-9]{16}|loc_(?:poster|fanart)_[a-f0-9]{20})\.webp"
    r"|posters/(?:fanart_[\w.-]+\.webp|raw_[\w.-]+\.jpg)"
    r"|stills/[\w.-]{2}/[\w.-]+_\d{2}\.webp", re.ASCII
)


class ManagedArtwork:
    """Resolve on demand. Opening a large library does not walk it or probe the old drive."""

    def __init__(self, db: DatabaseManager, assets_dir: Path):
        self.db = db
        self.root = Path(assets_dir)
        self._library_roots: tuple[tuple[int, ...], tuple[str, ...]] = ((), ())

    def _in_library(self, path: str) -> bool:
        version = self.db.version("libraries")
        cached, roots = self._library_roots
        if cached != version:
            with self.db.catalog_db() as conn:
                roots = tuple(
                    str(r[0]).replace("\\", "/").rstrip("/").casefold() + "/"
                    for r in conn.execute("SELECT root_path FROM libraries WHERE root_path != ''")
                )
            self._library_roots = (version, roots)
        return path.casefold().startswith(roots)

    def moved_copy(self, raw: str) -> Path | None:
        norm = raw.replace("\\", "/")
        base, sep, rel = norm.rpartition("/assets/")
        if not sep or not _GENERATED.fullmatch(rel):
            return None
        if (base.rsplit("/", 1)[-1] not in ("data", ".avera-data")
                or not re.match(r"^(?:[a-zA-Z]:/|/(?!/)|\.avera-data/)", norm)
                or ":" in norm[2:] or "\x00" in norm or {"", ".", ".."}.intersection(norm.lstrip("/").split("/"))):
            return None
        target = self.root / rel
        if target == Path(norm) or self._in_library(norm):
            return None
        # Neither links nor Windows junctions inside a copied folder may redirect us.
        try:
            path = self.root
            for part in rel.split("/"):
                path = path / part
                info = path.lstat()
                if (stat.S_ISLNK(info.st_mode)
                        or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
                    return None
            if stat.S_ISREG(info.st_mode) and target.resolve(strict=True).is_relative_to(self.root.resolve()):
                return target
        except FileNotFoundError:
            # An incomplete copy must show missing artwork, not stat a disconnected old drive.
            return target
        except (OSError, ValueError, RuntimeError):
            pass
        return None

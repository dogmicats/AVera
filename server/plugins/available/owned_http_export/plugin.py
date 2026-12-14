"""Opt-in example for self-hosted direct video files. Never activated by playing a URL."""
from contextlib import contextmanager
import http.client
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from server.ingest.copy_files import CopyIssue, FORMATS


@contextmanager
def open_export(*, library_key, source_id, canonical_key, url):
    parts = urlsplit(url)
    if parts.scheme not in ("https", "http") or not parts.hostname or parts.username or parts.password:
        raise CopyIssue("provider")
    client = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    connection = client(parts.hostname, parts.port, timeout=15)
    try:
        path = (parts.path or "/") + ("?" + parts.query if parts.query else "")
        connection.request("GET", path, headers={"Accept": "video/*, application/octet-stream",
                                                "Accept-Encoding": "identity"})
        response = connection.getresponse()
        if response.status != 200:
            if response.status == 429:
                raise CopyIssue("wait")
            raise CopyIssue("provider")
        if (response.getheader("Content-Range") or response.getheader("Transfer-Encoding")
                or response.getheader("Content-Encoding", "identity").lower() != "identity"):
            raise CopyIssue("incomplete")
        size = int(response.getheader("Content-Length", "0"))
        mime = response.getheader("Content-Type", "").partition(";")[0].strip().lower()
        if size <= 0 or (not mime.startswith("video/") and mime != "application/octet-stream"):
            raise CopyIssue("invalid")
        ext = PurePosixPath(parts.path).suffix.lower()
        if ext not in FORMATS:
            ext = {"video/mp4": ".mp4", "video/webm": ".webm", "video/x-matroska": ".mkv",
                   "video/quicktime": ".mov", "video/mp2t": ".ts"}.get(mime)
        if not ext:
            raise CopyIssue("invalid")
        # An ordinary HTTP server cannot prove a future playback request will
        # stream the exact bytes it serves today. Do not transfer timestamps.
        yield {"suffix": ext, "size_bytes": size, "chunks": iter(lambda: response.read(1024 * 1024), b""),
               "same_cut": False}
    finally:
        connection.close()


def setup(api):
    cfg = api.config
    if cfg.get("allow_export") is not True:
        return
    library = str(cfg.get("library") or "").strip()
    prefix = str(cfg.get("export_prefix") or "").strip()
    if not library or not prefix:
        raise ValueError("请填写获授权的媒体库名称和目录网址。")
    with api.db.catalog_db() as db:
        rows = db.execute("SELECT library_key FROM libraries WHERE (library_key=? OR name=?) "
                          "AND provider IN ('local','strm')", (library, library)).fetchall()
    if len(rows) != 1:
        raise ValueError("找不到唯一的来源库，请确认库名称或改用库标识。")
    api.register_media_export(rows[0][0], open_export, url_prefix=prefix)

"""Shared zstd decoding for compressed session files.

Tries the stdlib ``compression.zstd`` module (Python 3.14+), the
``zstandard`` package, and the ``zstd`` CLI, in that order. Raises
``ZstdDecodeError`` when no backend can decode the payload.
"""

from __future__ import annotations

import io
import shutil
import subprocess


class ZstdDecodeError(OSError):
    """Raised when a zstd payload cannot be decoded by any backend."""


def decompress_zstd(data: bytes) -> bytes:
    errors: list[str] = []

    try:
        from compression import zstd as _stdlib_zstd
    except ImportError:
        _stdlib_zstd = None
    if _stdlib_zstd is not None:
        try:
            return _stdlib_zstd.decompress(data)
        except Exception as exc:  # ZstdError and input-shape errors
            errors.append(f"compression.zstd: {exc}")

    try:
        import zstandard as _zstandard
    except ImportError:
        _zstandard = None
    if _zstandard is not None:
        try:
            src = io.BytesIO(data)
            with _zstandard.ZstdDecompressor().stream_reader(
                src, read_across_frames=True,
            ) as reader:
                return reader.read()
        except Exception as exc:
            errors.append(f"zstandard: {exc}")

    if shutil.which("zstd"):
        try:
            proc = subprocess.run(
                ["zstd", "-dc"], input=data, capture_output=True, timeout=120,
                check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            errors.append(f"zstd CLI: {exc}")
        else:
            if proc.returncode == 0:
                return proc.stdout
            detail = proc.stderr.decode("utf-8", "replace").strip()
            errors.append(f"zstd CLI: {detail or 'exit ' + str(proc.returncode)}")

    detail = "; ".join(errors) if errors else "no zstd backend found"
    raise ZstdDecodeError(
        "cannot decode zstd session file — install Python 3.14+ "
        "(compression.zstd), the 'zstandard' package, or the zstd CLI "
        f"({detail})"
    )
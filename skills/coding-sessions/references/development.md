# Development notes

How `session_extract.py` is structured, for maintaining or extending it.

- The script uses a plug-in interface: each source implements the
  `SessionSource` ABC defined in `sources/base.py`. Adapters extract
  structured data (dataclasses); the CLI's shared formatters render
  output identically regardless of source.
- `sources/__init__.py` holds the registry: `SOURCES` maps `--source`
  names to adapter instances and `AUTO_DETECT_ORDER` drives
  auto-detection (opencode first — its `ses_` prefix is indexed).
- Adapters:
  - `sources/claude.py` — Claude Code JSONL adapter.
  - `sources/codex.py` — Codex rollout JSONL adapter.
  - `sources/codex_prices.py` — model price table for Codex cost
    estimates.
  - `sources/opencode.py` — union adapter that reads both opencode
    schemas.
  - `sources/opencode_v1.py` — opencode V1 table adapter.
  - `sources/opencode_v2.py` — opencode V2 table adapter.
  - `sources/opencode_base.py` — shared opencode database helpers and
    schema detection.
  - `sources/dsh.py` — DeepSeek harness JSONL adapter (plain or zstd).
  - `sources/zstd_util.py` — shared zstd decoding: stdlib
    `compression.zstd` (Python 3.14+), the `zstandard` package, or the
    `zstd` CLI, in that order.
- To add a new source, create a new module in `sources/`, implement the
  `SessionSource` interface, and register it in `sources/__init__.py`.
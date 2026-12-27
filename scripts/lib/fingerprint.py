#!/usr/bin/env python3
"""File digests: one implementation, every truncation length stays put.

Five call sites used to roll their own sha256 — full-length, [:16], [:12],
chunked or whole-read — and the lengths are load-bearing: run.yaml stores
recipe_digest as [:16], delegation records store checker as [:12], and
sediment pins full 64-char hashes that stored records must keep matching.
This module unifies the *implementation* (chunked reads, so a large file
never lands whole in memory) while each caller keeps the exact digest form
its stored values already use. Unify the code, never the product.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Iterable

_CHUNK = 1 << 16


def file_sha256(path: Path) -> str:
    """The file's sha256 hex digest, read in chunks (large-file safe)."""
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(_CHUNK), b""):
            digest.update(chunk)
    return digest.hexdigest()


def digest_short(data: bytes | str, n: int) -> str:
    """The first n hex chars of data's sha256.

    `data` may be raw bytes (hashed first) or an already-computed hex digest
    (sliced as-is), so a caller hashing a file and one holding a stored
    full digest both shorten through the same door.
    """
    text = data if isinstance(data, str) else hashlib.sha256(data).hexdigest()
    return text[:n]


def multi_file_digest(paths: Iterable[Path]) -> str:
    """One sha256 over several files: name, NUL, content — in the order given.

    The NUL separator keeps `a` + `bc` from hashing the same as `ab` + `c`,
    and the name rides along so two same-content files still differ. A
    missing file contributes nothing: the checker version digests optional
    schema files without requiring them.
    """
    digest = hashlib.sha256()
    for path in paths:
        path = Path(path)
        if not path.is_file():
            continue
        digest.update(path.name.encode("utf-8") + b"\0")
        with path.open("rb") as handle:
            for chunk in iter(lambda: handle.read(_CHUNK), b""):
                digest.update(chunk)
    return digest.hexdigest()

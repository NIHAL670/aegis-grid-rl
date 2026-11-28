"""Canonical episode serialization and hash chaining."""

import hashlib
import json


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_hex(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def chain(prev_hex, record):
    return sha256_hex(prev_hex + "|" + canonical_json(record))


def _pythonize(x):
    """Convert numpy integer arrays/scalars (Gymnasium actions) to Python ints.
    Floats and other types are left as-is so validation rejects them."""
    try:
        import numpy as np  # optional
    except ImportError:  # pragma: no cover
        np = None
    if np is not None:
        if isinstance(x, np.ndarray):
            if np.issubdtype(x.dtype, np.integer) or x.dtype == np.bool_:
                return [_pythonize(v) for v in x.tolist()]
            return x.tolist()
        if isinstance(x, np.bool_):
            return bool(x)
        if isinstance(x, np.integer):
            return int(x)
    if isinstance(x, dict):
        return {k: _pythonize(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_pythonize(v) for v in x]
    return x


def encode_action(action, max_bytes):
    """Canonical wire form of an action; None if unencodable/oversize.
    Both the env and the oracle interpret ONLY this text."""
    try:
        text = json.dumps(_pythonize(action), sort_keys=True,
                          separators=(",", ":"), allow_nan=False)
    except (TypeError, ValueError, RecursionError, OverflowError):
        return None
    if len(text.encode("utf-8")) > max_bytes:
        return None
    return text


def decode_action(text):
    if text is None:
        return None
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None

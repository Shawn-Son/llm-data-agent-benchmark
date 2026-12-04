"""Value normalization shared by the probes (spec Sec. 2.3) and DER's key candidates."""
from __future__ import annotations
import re
from typing import Any

_KEEP = re.compile(r'[^a-z0-9]')


def norm(v: Any) -> str:
    """Lower case, letters and digits only ('Get Me-Bodied!' -> 'getmebodied'); None -> ''."""
    if v is None: return ''
    if isinstance(v, float) and v.is_integer(): v = int(v)
    return _KEEP.sub('', str(v).lower())


def key_norm(v: Any) -> str:
    """norm, then leading zeros dropped from an all-digit string (' 00123 ' -> '123'; '000' -> '')."""
    n = norm(v)
    return n.lstrip('0') if n.isdigit() else n

"""Catalog identifiers from swWzdHoleStandards_e and swWzdHoleStandardFastenerTypes_e.

One specific fastener family per shape. The host database must also confirm
the exact standard, fastener and size. Do not substitute ISO when unavailable.
"""
import re
from typing import Literal

HoleStandard = Literal["ISO", "GB", "DIN", "JIS", "ANSI_METRIC", "KS"]
ThreadRepresentation = Literal["cosmetic", "modeled"]

# Socket head cap / countersunk head / screw clearance / tap drill / tapped hole.
# Countersunk families vary: GB lobular socket, JIS flat, ANSI flat socket 82,
# KS cross head. Always read the actual angle rather than assuming 90 degrees.
_CATALOG = {
    "ISO":         (8,  139, 140, 144, 145, 147),
    "GB":          (13, 361, 362, 356, 357, 359),
    "DIN":         (4,   67,  68,  73,  74,  76),
    "JIS":         (9,  156, 158, 161, 162, 164),
    "ANSI_METRIC": (1,   33,  35,  40,  41,  43),
    "KS":          (14, 458, 456, 451, 452, 455),
}
STANDARD_IDS = {key: row[0] for key, row in _CATALOG.items()}
_FAMILY = {"counterbore": 1, "countersink": 2, "clearance": 3,
           "straight": 3, "tap_drill": 4, "tapped": 5}


def fastener_id(standard, kind):
    """Return the native database ID, not a localized feature name."""
    if standard not in STANDARD_IDS or kind not in _FAMILY:
        raise ValueError(f"未支持的孔标准或类型: {standard}, {kind}")
    return _CATALOG[standard][_FAMILY[kind]]


def metric_nominal_mm(size):
    """Read a metric nominal for clearance checks only. Keep the exact catalog key."""
    match = re.fullmatch(r"M\s*(\d+(?:[.,]\d+)?)(?:\s*[x×]\s*\d+(?:[.,]\d+)?)?", size.strip(), re.I)
    return float(match[1].replace(",", ".")) if match else None

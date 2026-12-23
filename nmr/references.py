"""化学シフトの基準の値。残留溶媒は Fulmer ら (Organometallics 2010, 29, 2176) の値。"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Reference:
    label: str
    ppm: float
    multiplet: bool = False     # 重水素との結合で割れる。中央の線を基準にする


PROTON = [
    Reference("CDCl₃ (CHCl₃)", 7.26), Reference("DMSO-d₆", 2.50, True), Reference("TMS", 0.0),
    Reference("CD₃OD", 3.31, True), Reference("D₂O", 4.79), Reference("アセトン-d₆", 2.05, True),
    Reference("CD₃CN", 1.94, True), Reference("C₆D₆", 7.16), Reference("CD₂Cl₂", 5.32, True),
    Reference("THF-d₈", 3.58), Reference("トルエン-d₈", 2.08, True),
]
CARBON = [
    Reference("CDCl₃", 77.16, True), Reference("DMSO-d₆", 39.52, True), Reference("TMS", 0.0),
    Reference("CD₃OD", 49.00, True), Reference("アセトン-d₆", 29.84, True), Reference("CD₃CN", 1.32, True),
    Reference("C₆D₆", 128.06, True), Reference("CD₂Cl₂", 53.84, True), Reference("THF-d₈", 67.21, True),
    Reference("トルエン-d₈", 20.43, True),
]
_TABLES = {"1H": PROTON, "13C": CARBON}

# acqus の SOLVENT の書き方(小文字にして比べる) → 一覧の名前の先頭
_SOLVENTS = {
    "cdcl3": "CDCl₃", "dmso": "DMSO", "dmso-d6": "DMSO", "meod": "CD₃OD", "cd3od": "CD₃OD", "d2o": "D₂O",
    "h2o+d2o": "D₂O", "acetone": "アセトン", "acetone-d6": "アセトン", "cd3cn": "CD₃CN", "c6d6": "C₆D₆",
    "cd2cl2": "CD₂Cl₂", "thf": "THF", "thf-d8": "THF", "tol": "トルエン", "toluene": "トルエン", "toluene-d8": "トルエン",
}


def references(nucleus):
    return _TABLES.get(nucleus, [])


def solvent_reference(nucleus, solvent):
    """測定に記録された溶媒の基準。知らない溶媒・核種なら None。"""
    start = _SOLVENTS.get(solvent.lower())
    if start is None:
        return None
    return next((r for r in references(nucleus) if r.label.startswith(start)), None)


def nucleus_label(nucleus):
    """"13C" → "¹³C"。"""
    digits = "".join(c for c in nucleus if c.isdigit())
    return digits.translate(str.maketrans("0123456789", "⁰¹²³⁴⁵⁶⁷⁸⁹")) + nucleus[len(digits):]


def solvent_label(solvent):
    return solvent.translate(str.maketrans("0123456789", "₀₁₂₃₄₅₆₇₈₉")) if solvent[:1].isalpha() else solvent

"""Bruker TopSpin の1次元の測定フォルダを読む(標準ライブラリと numpy だけ)。書き込みは一切しない。

構成は 測定名 / 実験番号 / {acqus, fid, pdata / 処理番号 / {procs, 1r, 1i, title, intrng, integrals.txt, peaklist.xml}}。
"""
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field

import numpy as np

MAX_FOUND = 300        # データの置き場ごと選ばれたときに、際限なく開かない
SEARCH_DEPTH = 3       # 選んだフォルダから実験番号のフォルダまで


class BrukerError(ValueError):
    """読めないフォルダ・ファイル。文はそのまま利用者に見せる。"""


@dataclass
class RawSpectrum:
    """処理済みの1次元スペクトル。real / imag は強度の倍率(NC_proc)を戻した値。並びは大きい ppm から。"""

    path: str                 # 処理番号のフォルダ(…/22/pdata/1)
    name: str                 # 測定名(フォルダ名)
    expno: str
    procno: str
    title: str
    nucleus: str              # "1H" / "13C" など
    solvent: str              # acqus の SOLVENT("CDCl3" など)
    frequency: float          # 観測周波数 (MHz)
    left_ppm: float           # 先頭の点の ppm(OFFSET)
    width_ppm: float          # 全幅
    real: np.ndarray
    imag: np.ndarray
    imag_estimated: bool = False    # 1i が無く、1r から計算した
    integrals: list = field(default_factory=list)   # [(左 ppm, 右 ppm, 値 | None), ...]
    peaks: list = field(default_factory=list)       # [ppm, ...]

    @property
    def size(self):
        return len(self.real)

    @property
    def step_ppm(self):
        return self.width_ppm / self.size


# ---------------------------------------------------------------- 探す
def find_spectra(folder):
    """フォルダから処理番号のフォルダを探す。測定名・実験番号・処理番号のどのフォルダでも、置き場そのものでもよい。

    実験番号ごとに、1r のある処理番号のうちいちばん小さいものを1つ返す(処理番号のフォルダを選んだときはそれだけ)。
    """
    folder = os.path.abspath(folder)
    if _is_procno(folder):
        return [folder]
    if os.path.basename(folder) == "pdata":
        folder = os.path.dirname(folder)
    found = []
    level = [folder]
    for _ in range(SEARCH_DEPTH):
        below = []
        for path in level:
            procno = _first_procno(path)
            if procno:
                found.append(procno)
            else:
                below.extend(_subfolders(path))
            if len(found) >= MAX_FOUND:
                return found
        level = below
    return found


def _subfolders(path):
    try:
        with os.scandir(path) as entries:
            return sorted((e.path for e in entries if e.is_dir()), key=_natural)
    except OSError:
        return []


def _natural(path):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", os.path.basename(path))]


def _is_procno(path):
    return os.path.isfile(os.path.join(path, "1r")) and os.path.isfile(os.path.join(path, "procs"))


def _first_procno(expno):
    pdata = os.path.join(expno, "pdata")
    return next((p for p in _subfolders(pdata) if _is_procno(p)), None) if os.path.isdir(pdata) else None


def explain_missing(folder):
    """何も見つからなかったときの説明。"""
    for root, _dirs, files in _walk(folder):
        if "2rr" in files:
            return "2次元の測定には対応していません(1次元の測定だけを開けます)。"
        if "ser" in files:
            return "2次元の測定には対応していません(1次元の測定だけを開けます)。"
        if "fid" in files:
            return "処理済みのスペクトル(pdata の 1r)がありません。TopSpin でフーリエ変換してから開いてください。"
    return ("TopSpin の測定が見つかりません。測定名のフォルダか、その中の実験番号(10 など)のフォルダを"
            "選んでください。")


def _walk(folder):
    base = os.path.abspath(folder).count(os.sep)
    for root, dirs, files in os.walk(folder):
        if root.count(os.sep) - base >= SEARCH_DEPTH + 2:
            dirs.clear()
        yield root, dirs, files


# ---------------------------------------------------------------- 読む
def read_parameters(path):
    """acqus / procs(JCAMP 形式)の ##$名前= 値。配列は読まない。文字の <> は外す。"""
    text = _text(path)
    out = {}
    for name, value in re.findall(r"^##\$(\w+)=[ \t]*(.*)$", text, re.MULTILINE):
        value = value.strip()
        if not value.startswith("("):
            out[name] = value[1:-1].strip() if value.startswith("<") and value.endswith(">") else value
    return out


def _text(path):
    with open(path, "rb") as f:
        raw = f.read()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("cp932", errors="replace")


def _number(params, name, where):
    try:
        value = float(params[name])
    except (KeyError, ValueError):
        raise BrukerError(f"{where} の {name} が読めません。") from None
    if not np.isfinite(value):
        raise BrukerError(f"{where} の {name} が正しくありません。")
    return value


def read_spectrum(procno_dir):
    procno_dir = os.path.abspath(procno_dir)
    expno_dir = os.path.dirname(os.path.dirname(procno_dir))
    try:
        procs = read_parameters(os.path.join(procno_dir, "procs"))
        real = _read_values(os.path.join(procno_dir, "1r"), procs)
    except OSError as e:
        raise BrukerError(f"測定を読めません: {e}") from e
    acqus_path = os.path.join(expno_dir, "acqus")
    acqus = read_parameters(acqus_path) if os.path.isfile(acqus_path) else {}

    frequency = _number(procs, "SF", "procs")
    width = _number(procs, "SW_p", "procs") / frequency if frequency > 0 else 0.0
    if width <= 0 or real.size < 16:
        raise BrukerError("procs の SF か SW_p が正しくないか、点が少なすぎます。")

    imag, estimated = None, False
    imag_path = os.path.join(procno_dir, "1i")
    if os.path.isfile(imag_path):
        imag = _read_values(imag_path, procs)
    if imag is None or imag.size != real.size:
        from .process import imaginary_from_real
        imag, estimated = imaginary_from_real(real), True

    spectrum = RawSpectrum(
        path=procno_dir, name=os.path.basename(os.path.dirname(expno_dir)), expno=os.path.basename(expno_dir),
        procno=os.path.basename(procno_dir), title=_title(procno_dir),
        nucleus=acqus.get("NUC1") or procs.get("AXNUC", ""), solvent=acqus.get("SOLVENT", ""),
        frequency=frequency, left_ppm=_number(procs, "OFFSET", "procs"), width_ppm=width,
        real=real, imag=imag, imag_estimated=estimated)
    # 積分とピークは付属の情報なので、読めなくてもスペクトルは開く
    for name, reader in (("integrals", read_integrals), ("peaks", read_peaks)):
        try:
            setattr(spectrum, name, reader(procno_dir))
        except (OSError, ValueError, ET.ParseError):
            pass
    return spectrum


def _read_values(path, procs):
    order = "<" if procs.get("BYTORDP", "0") == "0" else ">"
    kind = procs.get("DTYPP", "0")
    if kind not in ("0", "2"):
        raise BrukerError(f"対応していないデータの型です(DTYPP={kind})。")
    values = np.fromfile(path, dtype=order + ("i4" if kind == "0" else "f8")).astype(np.float64)
    size = int(_number(procs, "SI", "procs"))
    if values.size < size:
        raise BrukerError(f"{os.path.basename(path)} の長さが足りません({values.size} / {size} 点)。")
    # 整数で保存するとき TopSpin は 2^NC_proc で割っている。戻さないと、測定どうしの強度を比べられない
    return values[:size] * 2.0 ** float(procs.get("NC_proc", 0) or 0)


def _title(procno_dir):
    path = os.path.join(procno_dir, "title")
    return "\n".join(_text(path).strip().splitlines()) if os.path.isfile(path) else ""


def read_integrals(procno_dir):
    """TopSpin の積分範囲(intrng)に、値(integrals.txt)を付けて返す。"""
    path = os.path.join(procno_dir, "intrng")
    if not os.path.isfile(path):
        return []
    ranges = []
    for line in _text(path).splitlines():
        parts = line.split("#")[0].split()
        if len(parts) >= 2 and _is_number(parts[0]) and _is_number(parts[1]):
            a, b = float(parts[0]), float(parts[1])
            ranges.append((max(a, b), min(a, b)))
    values = _integral_values(os.path.join(procno_dir, "integrals.txt"))
    return [(a, b, _matching_value(a, b, values)) for a, b in ranges if a > b]


def _is_number(text):
    try:
        return bool(np.isfinite(float(text)))
    except ValueError:
        return False


def _integral_values(path):
    if not os.path.isfile(path):
        return []
    out = []
    for line in _text(path).splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[0].isdigit() and all(_is_number(p) for p in parts[1:]):
            out.append(tuple(float(p) for p in parts[1:]))
    return out


def _matching_value(a, b, values):
    # integrals.txt は小数3桁に丸めてある。書き出した後に範囲を直していれば一致しないので、値は使わない
    return next((v for x, y, v in values if abs(x - a) < 0.0011 and abs(y - b) < 0.0011), None)


def read_peaks(procno_dir):
    path = os.path.join(procno_dir, "peaklist.xml")
    if not os.path.isfile(path):
        return []
    found = {float(e.get("F1")) for e in ET.parse(path).iter("Peak1D") if _is_number(e.get("F1") or "")}
    return sorted(found, reverse=True)

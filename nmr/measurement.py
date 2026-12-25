"""1つの測定と、かけた補正・積分・ピーク。Qt にも本体にも依存しない。

元の配列は書き換えず、補正の値(state)だけを持つ。state は JSON にできる値だけの辞書で、
元に戻す操作とプロジェクトへの保存の両方がこれをそのまま使う。
"""
import copy

import numpy as np

from . import process
from .references import solvent_reference

HISTORY = 100
MANUAL_TERMS = 5        # 手動の多項式の係数 A〜E


def empty_state(pivot=0.0):
    return {
        "p0": 0.0, "p1": 0.0, "pivot": float(pivot),
        "baseline": no_baseline(),
        "shift": 0.0,
        "integrals": [],        # [[a, b], ...] 点の番号。a が大きい ppm の側
        "reference": None,      # [積分の番号, 値]
        "peaks": [],            # 点の番号
    }


def no_baseline():
    """kind は "none" / "auto" / "points" / "terms"。applied が False なら、まだ引いていない下書き。"""
    return {"kind": "none", "terms": [], "points": [], "applied": False}


class Measurement:
    def __init__(self, raw, state=None):
        self.raw = raw
        self.proton = raw.nucleus == "1H"
        self.solvent = solvent_reference(raw.nucleus, raw.solvent)
        self._undo, self._redo = [], []
        self.original = self._topspin_state()
        self.state = _checked(state, self.size) if state is not None else copy.deepcopy(self.original)
        self.recompute()

    # ---------------------------------------------------------------- 軸
    @property
    def size(self):
        return self.raw.size

    @property
    def step(self):
        return self.raw.step_ppm

    @property
    def digits(self):
        """ラベルの小数の桁。"""
        return 2 if self.proton else 1

    def ppm(self, index):
        return self.raw.left_ppm + self.state["shift"] - np.asarray(index, dtype=float) * self.step

    def index(self, ppm):
        return (self.raw.left_ppm + self.state["shift"] - np.asarray(ppm, dtype=float)) / self.step

    def full_range(self):
        return float(self.ppm(0)), float(self.ppm(self.size - 1))

    # ---------------------------------------------------------------- 計算
    def _topspin_state(self):
        """開いた直後の状態。補正なしで、TopSpin で付けた積分とピークを引き継ぐ。"""
        raw = self.raw
        state = empty_state(np.argmax(raw.real))
        to_index = lambda p: (raw.left_ppm - p) / raw.step_ppm      # noqa: E731
        inside = lambda i: 0 <= i <= raw.size - 1                   # noqa: E731
        values = []
        for left, right, value in raw.integrals:
            a, b = to_index(left), to_index(right)
            if inside(a) and inside(b):
                state["integrals"].append([float(a), float(b)])
                values.append(value)
        known = [(abs(v - round(v)), k) for k, v in enumerate(values) if v is not None and v > 0.5]
        if known:       # 基準は整数にいちばん近い値のもの(TopSpin で合わせた範囲)
            k = min(known)[1]
            state["reference"] = [k, float(values[k])]
        elif values:
            state["reference"] = [0, 1.0]
        state["peaks"] = [float(i) for i in map(to_index, raw.peaks) if inside(i)]
        return state

    def recompute(self):
        s = self.state
        self.phased = process.apply_phase(self.raw.real, self.raw.imag, s["p0"], s["p1"], s["pivot"])
        base = self.baseline_curve() if s["baseline"]["applied"] else None
        self.y = self.phased if base is None else self.phased - base
        self.noise = process.noise_level(self.y)
        away = self.y if self.solvent is None else self.y[~self._solvent_mask()]
        self.top = float(self.y.max()) if self.y.max() > 0 else 1.0
        # しきい値の基準。溶媒がいちばん高い測定(¹³C など)でも、試料のピークを基準にする
        self.sample_top = float(away.max()) if away.size and away.max() > 0 else self.top

    def baseline_curve(self):
        """今のベースラインの線(下書きも含む)。無ければ None。"""
        b = self.state["baseline"]
        if b["kind"] == "points" and b["points"]:
            return process.curve_through(b["points"], self.size)
        if b["kind"] in ("auto", "terms") and b["terms"]:
            return process.polynomial(b["terms"], self.size)
        return None

    # ---------------------------------------------------------------- 履歴
    def remember(self):
        """変える前に呼ぶ。"""
        self._undo.append(copy.deepcopy(self.state))
        del self._undo[:-HISTORY]
        self._redo.clear()

    def forget_unchanged(self):
        """remember の後で何も変わらなかったら、履歴から取り除く。"""
        if self._undo and self._undo[-1] == self.state:
            self._undo.pop()

    def can_undo(self):
        return bool(self._undo)

    def can_redo(self):
        return bool(self._redo)

    def undo(self):
        self._step(self._undo, self._redo)

    def redo(self):
        self._step(self._redo, self._undo)

    def drop_redo(self):
        self._redo.clear()

    def _step(self, source, target):
        if source:
            target.append(self.state)
            self.state = source.pop()
            self.recompute()

    def reset(self):
        self.remember()
        self.state = copy.deepcopy(self.original)
        self.forget_unchanged()
        self.recompute()

    def use_topspin_positions(self):
        """積分とピークだけを、TopSpin で付けたものに戻す。"""
        for key in ("integrals", "reference", "peaks"):
            self.state[key] = copy.deepcopy(self.original[key])

    # ---------------------------------------------------------------- 位相
    def turn(self, order, degrees):
        self.state["p0" if order == 0 else "p1"] += float(degrees)
        self.recompute()

    def set_phase(self, p0, p1):
        self.state["p0"], self.state["p1"] = float(p0), float(p1)
        self.recompute()

    def set_pivot(self, index):
        s = self.state
        s["p0"] = float(process.move_pivot(s["p0"], s["p1"], s["pivot"], index, self.size))
        s["pivot"] = float(index)

    def auto_phase(self):
        self.set_phase(*process.auto_phase(self.raw.real, self.raw.imag, self.state["pivot"]))

    # ---------------------------------------------------------------- ベースライン
    def set_baseline(self, kind, terms=(), points=(), applied=False):
        self.state["baseline"] = {"kind": kind, "terms": [float(t) for t in terms],
                                  "points": [[float(x), float(y)] for x, y in points], "applied": bool(applied)}
        self.recompute()

    def auto_baseline(self):
        self.set_baseline("auto", terms=process.auto_baseline(self.phased), applied=True)

    def level_near(self, index):
        """点を置く高さ。雑音を拾わないよう、周りの中央値にする。"""
        half = max(8, self.size // 2000)
        lo = int(np.clip(index - half, 0, self.size - 1))
        return float(np.median(self.phased[lo:lo + 2 * half + 1]))

    def add_baseline_point(self, index):
        b = self.state["baseline"]
        points = b["points"] if b["kind"] == "points" else []
        self.set_baseline("points", points=[*points, [index, self.level_near(index)]])

    # ---------------------------------------------------------------- 校正
    def calibrate(self, index, ppm):
        self.state["shift"] += float(ppm) - float(self.ppm(index))
        self.recompute()

    def set_shift(self, ppm):
        self.state["shift"] = float(ppm)
        self.recompute()

    def find_solvent(self):
        """残留溶媒のピークの位置。見つからなければ None。"""
        ref = self.solvent
        if ref is None:
            return None
        reach = 0.15 if self.proton else 1.5
        a, b = self.index(ref.ppm + reach), self.index(ref.ppm - reach)
        lo, hi = int(np.clip(a, 0, self.size - 1)), int(np.clip(b, 0, self.size - 1))
        if hi - lo < 5:
            return None
        local = float(self.y[lo:hi + 1].max())
        found = np.array(process.detect_peaks(self.y, max(0.25 * local, 6 * self.noise), lo, hi))
        if not found.size:
            return None
        center = float(self.index(ref.ppm))
        if ref.multiplet:
            gap = (0.012 if self.proton else 0.4) / self.step
            groups = np.split(found, np.flatnonzero(np.diff(found) > gap) + 1)
            group = min(groups, key=lambda g: abs((g[0] + g[-1]) / 2 - center))
            found, center = group, (group[0] + group[-1]) / 2
        return float(found[np.argmin(np.abs(found - center))])

    def _solvent_mask(self):
        return np.abs(self.ppm(np.arange(self.size)) - self.solvent.ppm) < self.solvent_width()

    def solvent_width(self):
        return 0.03 if self.proton else 0.8

    def is_solvent(self, index):
        return self.solvent is not None and abs(float(self.ppm(index)) - self.solvent.ppm) < self.solvent_width()

    # ---------------------------------------------------------------- 積分
    def integral_values(self):
        s = self.state
        areas = [process.integrate(self.y, a, b) for a, b in s["integrals"]]
        if not areas:
            return []
        k, value = s["reference"] or (0, 1.0)
        return [area * value / areas[k] if areas[k] else 0.0 for area in areas]

    def add_integral(self, a, b):
        a, b = sorted((float(np.clip(a, 0, self.size - 1)), float(np.clip(b, 0, self.size - 1))))
        if b - a < 2:
            return
        self.state["integrals"].append([a, b])
        if self.state["reference"] is None:
            self.state["reference"] = [len(self.state["integrals"]) - 1, 1.0]

    def move_edge(self, k, side, index):
        a, b = self.state["integrals"][k]
        if side == 0:
            a = float(np.clip(index, 0, b - 2))
        else:
            b = float(np.clip(index, a + 2, self.size - 1))
        self.state["integrals"][k] = [a, b]

    def split_integral(self, k, index):
        a, b = self.state["integrals"][k]
        if a + 2 <= index <= b - 2:
            self.state["integrals"][k] = [a, float(index)]
            self.state["integrals"].append([float(index), b])

    def remove_integrals(self, indices):
        s, drop = self.state, set(indices)
        kept = [k for k in range(len(s["integrals"])) if k not in drop]
        ref = s["reference"]
        s["integrals"] = [s["integrals"][k] for k in kept]
        if not kept:
            s["reference"] = None
        elif ref and ref[0] in kept:
            s["reference"] = [kept.index(ref[0]), ref[1]]
        else:
            s["reference"] = [0, ref[1] if ref else 1.0]

    def set_reference(self, k, value=None):
        old = self.state["reference"]
        self.state["reference"] = [int(k), float(value if value is not None else old[1] if old else 1.0)]

    def auto_integrals(self, percent, skip_solvent=True):
        peaks = self.find_all_peaks(percent, skip_solvent)
        gap, margin, longest = (0.04, 0.008, 0.06) if self.proton else (0.3, 0.05, 0.6)
        ranges = process.auto_ranges(self.y, peaks, gap / self.step, margin / self.step, longest / self.step)
        self.state["integrals"] = [list(r) for r in ranges]
        self.state["reference"] = [0, 1.0] if ranges else None

    # ---------------------------------------------------------------- ピーク
    @property
    def default_percent(self):
        return 2.0 if self.proton else 3.0

    def _min_distance(self):
        return (0.0015 if self.proton else 0.05) / self.step

    def find_all_peaks(self, percent, skip_solvent=True):
        level = max(self.sample_top * percent / 100.0, 10 * self.noise)
        found = process.detect_peaks(self.y, level, min_distance=self._min_distance())
        return [i for i in found if not (skip_solvent and self.is_solvent(i))]

    def auto_peaks(self, percent, skip_solvent=True):
        self.state["peaks"] = self.find_all_peaks(percent, skip_solvent)

    def pick_box(self, a, b, level):
        """囲んだ範囲のピークを、下の辺より高いもので置き換える。見つけた数を返す。"""
        found = process.detect_peaks(self.y, max(level, 3 * self.noise), a, b, self._min_distance())
        lo, hi = sorted((a, b))
        self.state["peaks"] = [p for p in self.state["peaks"] if not lo <= p <= hi] + found
        return len(found)

    def add_peak(self, index):
        if all(abs(p - index) > 0.5 for p in self.state["peaks"]):
            self.state["peaks"].append(float(index))

    def remove_peaks(self, peaks):
        drop = set(peaks)
        self.state["peaks"] = [p for p in self.state["peaks"] if p not in drop]

    def peaks_between(self, a, b):
        lo, hi = sorted((a, b))
        return [p for p in self.state["peaks"] if lo <= p <= hi]

    def height(self, index):
        return float(self.y[int(np.clip(round(float(index)), 0, self.size - 1))])

    def nearest_top(self, index, reach):
        return process.nearest_top(self.y, index, reach)


def format_ppm(value, digits):
    text = f"{float(value):.{digits}f}"
    return text[1:] if text.startswith("-") and not text.strip("-0.") else text      # -0.00 と出さない


def _checked(state, size):
    """保存された補正の値。欠けた項目は既定で補い、範囲の外を指すものは捨てる(測定し直して点数が変わったときなど)。"""
    clean = empty_state()
    for key in ("p0", "p1", "pivot", "shift"):
        clean[key] = float(state.get(key, 0.0))
    b = state.get("baseline") or {}
    if b.get("kind") in ("auto", "points", "terms"):
        clean["baseline"] = {"kind": b["kind"], "terms": [float(t) for t in b.get("terms", [])],
                             "points": [[float(x), float(y)] for x, y in b.get("points", [])],
                             "applied": bool(b.get("applied"))}
    ok = lambda i: 0 <= i <= size - 1       # noqa: E731
    kept = [k for k, (a, c) in enumerate(state.get("integrals", [])) if ok(a) and ok(c) and a < c]
    clean["integrals"] = [[float(v) for v in state["integrals"][k]] for k in kept]
    ref = state.get("reference")
    if kept:
        clean["reference"] = [kept.index(ref[0]), float(ref[1])] if ref and ref[0] in kept else [0, 1.0]
    clean["peaks"] = [float(p) for p in state.get("peaks", []) if ok(p)]
    return clean

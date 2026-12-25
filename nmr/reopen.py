"""保存した補正を、今の測定に合わせる。Qt にも本体にも依存しない。

位置は点の番号で保存しているので、保存した後に TopSpin で点数や幅を変えられると別の場所を指す。
保存したときの軸(axis)を一緒に残しておき、開くときに同じ場所の番号へ直す。

TopSpin の校正は、基準の周波数 SF と、それに合わせた左端の ppm(OFFSET)だけを変える。Hz で測った左端は動かない
ので、処理し直しと校正が同時にあっても、番号の直し方(Hz で合わせる)と校正の差(SF の差)を分けられる。
"""
import copy
import zlib

import numpy as np

from .measurement import Measurement

SAME_PPM = 1e-4         # これより小さい校正の差は、同じとみなす


def axis_of(raw):
    """保存しておく、測定の軸とデータの目印。"""
    return {"size": raw.size, "left": float(raw.left_ppm), "width": float(raw.width_ppm),
            "frequency": float(raw.frequency), "data": zlib.crc32(np.asarray(raw.real, dtype="<f8").tobytes())}


def reopen(raw, saved, axis, view, notices=()):
    """(Measurement, 表示範囲, 知らせ)。saved は保存した state、axis は保存したときの軸(v0.1.0 で保存したものは None)。

    知らせは {"kind", "text"} の辞書。kind は "positions" / "calibration" / "corrections" / "unknown"。
    """
    if saved is None:
        return Measurement(raw), view, []
    now = axis_of(raw)
    if axis == now:
        return Measurement(raw, saved), view, list(notices)
    if axis is None:
        m = Measurement(raw, saved)
        lost = _lost(saved, m.state)
        if not any(lost) and not _odd_width(view, m):
            return m, view, list(notices)
        return m, _fitted(view, m), [{"kind": "unknown", "text": _unknown_text(lost)}]

    state = copy.deepcopy(saved)
    fresh = {}
    scale, start = _mapping(axis, now)
    moved = (scale, start) != (1.0, 0.0)
    if moved:
        _move(state, scale, start, axis, now)
    recalibrated = _calibration(axis, now)
    if state.get("shift"):          # 保存したときと同じ ppm のままにする(足すと二重になる)
        state["shift"] -= recalibrated
        if abs(recalibrated) >= SAME_PPM:
            if abs(state["shift"]) < SAME_PPM:
                state["shift"] = 0.0        # どちらでも同じ値に合わせていた
            else:
                fresh["calibration"] = {"shift": state["shift"], "text": (
                    f"保存した後に、TopSpin でも校正されています({recalibrated:+.3f} ppm)。"
                    "どちらの校正を使うか選んでください。いまは、保存したときの校正で表示しています。")}
    m = Measurement(raw, state)
    if moved and (state.get("integrals") or state.get("peaks")):
        fresh["positions"] = {"text": _moved_text(axis, now, _lost(state, m.state))}
    if axis["data"] != now["data"] and (m.state["p0"] or m.state["p1"] or m.state["baseline"]["applied"]):
        fresh["corrections"] = {"text": (
            "保存した後に、TopSpin でスペクトルが変わっています。ここでかけた位相・ベースラインの補正が"
            "二重になっていないか、確かめてください。")}
    if abs(recalibrated) >= SAME_PPM:       # 前の校正についての、答えていない問いは古い
        notices = [n for n in notices if n["kind"] != "calibration"]
    kept = [n for n in notices if n["kind"] not in fresh]
    whole = view and view[0] - view[1] > axis["width"] * (1 - 1.25 / axis["size"])
    return m, m.full_range() if whole else _fitted(view, m), kept + [{"kind": k, **v} for k, v in fresh.items()]


def _mapping(old, new):
    """前の番号 i の場所は、今の番号 scale * i + start。"""
    if old["data"] == new["data"]:
        return 1.0, 0.0
    hz = lambda a: a["width"] * a["frequency"] / a["size"]      # noqa: E731
    left = ((new["frequency"] - old["frequency"]) * 1e6
            + new["left"] * new["frequency"] - old["left"] * old["frequency"])
    scale, start = hz(old) / hz(new), left / hz(new)
    if abs(start) < 0.5 and abs(start + (scale - 1) * old["size"]) < 0.5:
        return 1.0, 0.0         # 違いは procs の数字の丸めだけ
    return scale, start


def _calibration(old, new):
    """TopSpin の校正で、同じ信号の ppm がどれだけ変わったか。"""
    if old["frequency"] != new["frequency"]:
        return (old["frequency"] - new["frequency"]) / new["frequency"] * 1e6
    return new["left"] - old["left"] if old["data"] == new["data"] else 0.0


def _move(state, scale, start, old, new):
    last = new["size"] - 1

    def to(i):
        i = scale * i + start
        return min(max(i, 0.0), float(last)) if -1 <= i <= last + 1 else i      # 端の1点の差で捨てない
    state["pivot"] = scale * state.get("pivot", 0.0) + start
    state["p1"] = state.get("p1", 0.0) * new["width"] / old["width"]     # p1 は全幅での変化
    state["integrals"] = [[to(a), to(b)] for a, b in state.get("integrals", [])]
    state["peaks"] = [to(p) for p in state.get("peaks", [])]
    baseline = state.get("baseline") or {}
    baseline["points"] = [[scale * x + start, y] for x, y in baseline.get("points", [])]
    if baseline.get("terms"):       # 横の値は幅の中の割合なので、前の割合 = a * 今の割合 + b を代入する
        a = new["size"] / (scale * old["size"])
        b = a - 1 - 2 * start / (scale * old["size"])
        terms = np.zeros(1)
        for term in reversed(baseline["terms"]):
            terms = np.convolve(terms, [b, a])
            terms[0] += term
        baseline["terms"] = [float(t) for t in terms[:len(baseline["terms"])]]


def _lost(before, after):
    """範囲の外になって捨てた積分とピークの数と、基準の積分を捨てたか。"""
    integrals, reference = before.get("integrals", []), before.get("reference")
    lost_reference = bool(reference and after["integrals"]) and not any(
        r in after["integrals"] for r in integrals[reference[0]:reference[0] + 1])
    return (len(integrals) - len(after["integrals"]), len(before.get("peaks", [])) - len(after["peaks"]),
            lost_reference)


def _lost_text(lost):
    integrals, peaks, reference = lost
    parts = [f"積分 {integrals} 件"] * bool(integrals) + [f"ピーク {peaks} 件"] * bool(peaks)
    text = f"範囲の外になった{'と'.join(parts)}は外しました。" if parts else ""
    return text + ("基準の積分も外れたので、いちばん上の積分を 1 にしています。" if reference else "")


def _moved_text(old, new, lost):
    if old["size"] != new["size"]:
        change = f"{old['size']} → {new['size']} 点"
    elif abs(old["width"] - new["width"]) > 1e-3:
        change = f"幅 {old['width']:.1f} → {new['width']:.1f} ppm"
    else:
        change = "範囲が違います"
    return (f"保存した後に、TopSpin で処理し直されています({change})。積分とピークをどうするか選んでください。"
            "いまは、保存したときと同じ場所に合わせています。" + _lost_text(lost))


def _unknown_text(lost):
    return ("保存した後に、TopSpin で処理し直されているようです。v0.1.0 で保存した測定なので、位置を合わせられません。"
            "積分とピークの場所を確かめてください。" + _lost_text(lost))


def _odd_width(view, m):
    """全体を表示した幅が、今の測定と点数の分だけ合わない(軸の記録が無いときの手がかり)。"""
    if not view:
        return False
    high, low = m.full_range()
    extra = (view[0] - view[1] - (high - low)) / m.step
    return extra > 0.25 or -20 < extra < -0.25


def _fitted(view, m):
    if not view:
        return view
    high, low = m.full_range()
    width = min(view[0] - view[1], high - low)
    left = min(max(view[0], low + width), high)
    return left, left - width

"""本体へ渡す Dataset を作る。"""
from dataclasses import asdict, dataclass, fields

import numpy as np
import pandas as pd
from graphica.plugin import Dataset

from .measurement import format_ppm
from .plot_types import INTEGRAL, LABEL_COL, PEAKS, VALUE_COL
from .process import running_integral
from .references import nucleus_label

PLUGIN_NAME = "nmr"
PPM_COL = "化学シフト (ppm)"
INTENSITY_COL = "強度"
INTEGRAL_COL = "積分"
INTEGRAL_COLOR = "#2ca02c"
PEAK_COLOR = "#7f7f7f"      # 明るい背景でも暗い背景でも読める灰色


@dataclass
class SendOptions:
    integrals: bool = True
    integral_style: str = "curve"       # "curve"(曲線を上に)/ "line"(範囲の線を下に)
    values: bool = True
    peaks: bool = True
    whole_range: bool = False
    normalize: bool = False             # 強度の最大を 100 に。定量に使えるよう、既定はそのまま
    invert_x: bool = True               # X 軸を右ほど小さい向きにする(プラグイン API 2.4 の本体だけ)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        known = {f.name: f.type for f in fields(cls)}
        options = cls(**{k: v for k, v in (data or {}).items() if k in known and isinstance(v, (bool, str))})
        if options.integral_style not in ("curve", "line"):
            options.integral_style = "curve"
        return options


def has_other_data(existing, subplot):
    """そのサブプロットに NMR 以外のデータがあるか。スペクトルから計算して作ったものは、列の名前で見分ける。"""
    return any(ds.subplot_target == subplot and ds.source_plugin != PLUGIN_NAME and ds.x_col_name != PPM_COL
               for ds in existing)


def base_name(measurement):
    raw = measurement.raw
    return f"{raw.name} ({raw.expno}, {nucleus_label(raw.nucleus)})"


def build_datasets(measurement, view, options, color):
    """グラフに送るデータセットの一覧。先頭がスペクトル。view は見えている範囲(左 ppm, 右 ppm)。"""
    m = measurement
    left, right = m.full_range() if options.whole_range else (max(view), min(view))
    lo = int(np.clip(np.ceil(m.index(left)), 0, m.size - 1))
    hi = int(np.clip(np.floor(m.index(right)), 0, m.size - 1))
    if hi - lo < 2:
        raise ValueError("送る範囲に点がありません。")
    y = m.y[lo:hi + 1]
    top = float(y.max()) if y.max() > 0 else 1.0
    factor = 100.0 / top if options.normalize else 1.0
    top *= factor
    # X は小さい順。本体の解析と、表示のときの間引きがこの並びを前提にしている
    spectrum = pd.DataFrame({PPM_COL: m.ppm(np.arange(lo, hi + 1))[::-1], INTENSITY_COL: y[::-1] * factor})
    name = base_name(m)
    out = [_dataset(m, name, spectrum, INTENSITY_COL, color, linewidth=1.0)]
    if options.integrals:
        table = _integral_table(m, lo, hi, top, options)
        if table is not None:
            out.append(_dataset(m, f"{name} 積分", table, INTEGRAL_COL, INTEGRAL_COLOR, plot_type=INTEGRAL,
                                linewidth=1.0, hide_from_legend=True))
    if options.peaks:
        peaks = sorted((p for p in m.state["peaks"] if lo <= p <= hi), reverse=True)
        if peaks:
            table = pd.DataFrame({PPM_COL: m.ppm(np.array(peaks)), INTENSITY_COL: [m.height(p) * factor for p in peaks],
                                  LABEL_COL: [format_ppm(m.ppm(p), m.digits) for p in peaks]})
            out.append(_dataset(m, f"{name} ピーク", table, INTENSITY_COL, PEAK_COLOR, plot_type=PEAKS,
                                linewidth=1.0, hide_from_legend=True))
    return out


def _integral_table(m, lo, hi, top, options):
    ranges = m.state["integrals"]
    values = m.integral_values()
    shown = [k for k in sorted(range(len(ranges)), key=lambda k: -ranges[k][0])
             if ranges[k][1] > lo and ranges[k][0] < hi]
    if not shown:
        return None
    tallest = max(abs(values[k]) for k in shown) or 1.0
    xs, ys, texts = [], [], []
    for k in shown:
        a, b = ranges[k]
        text = f"{values[k]:.2f}" if options.values else ""
        if options.integral_style == "curve":
            index, part = running_integral(m.y, a, b)
            x, y = m.ppm(index)[::-1], (0.03 + 0.42 * values[k] / tallest * part[::-1]) * top
            label = [text] + [""] * (len(x) - 1)            # 小さい ppm の端 = 曲線の終わり
        else:
            x0, x1 = float(m.ppm(b)), float(m.ppm(a))
            x = np.array([x0, x0, (x0 + x1) / 2, x1, x1])
            y = np.array([-0.025, -0.05, -0.05, -0.05, -0.025]) * top
            label = ["", "", text, "", ""]
        xs += [*x, np.nan]
        ys += [*y, np.nan]
        texts += [*label, ""]
    return pd.DataFrame({PPM_COL: xs[:-1], INTEGRAL_COL: ys[:-1], VALUE_COL: texts[:-1]})


def _dataset(m, name, df, y_col, color, **extra):
    ds = Dataset(name=name, df=df, x_col_name=PPM_COL, y_col_name=y_col)
    ds.color = color
    ds.source_plugin = PLUGIN_NAME
    ds.source_file = m.raw.path
    for key, value in extra.items():
        setattr(ds, key, value)
    return ds

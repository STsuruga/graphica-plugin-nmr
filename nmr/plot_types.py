"""本体のグラフに描くための plot type: 積分(曲線か範囲の線、値つき)と、ピークのラベル(縦書き、引き出し線つき)。"""
import numpy as np
from matplotlib.artist import Artist, allow_rasterization
from matplotlib.lines import Line2D
from matplotlib.text import Text
from matplotlib.transforms import IdentityTransform

INTEGRAL = "NMR 積分"
PEAKS = "NMR ピーク"
VALUE_COL = "値"            # 積分の値の文字(曲線の終わり / 線の中央の行だけに入れる)
LABEL_COL = "ラベル"        # ピークの ppm の文字
FONT_SIZE = 8

_NO_LINE = {"None", "none", "", " "}


def _texts(dataset, column, count):
    """描く点と同じ並びの文字。本体が点を間引いたり除いたりして数が合わなければ、付けない。"""
    df = dataset.visible_df
    if column not in df.columns or len(df) != count:
        return [""] * count
    return ["" if v is None or v != v else str(v) for v in df[column]]


def _legend(dataset):
    return "_nolegend_" if dataset.hide_from_legend else dataset.legend_label or dataset.name


def draw_integral(dataset, ax, x, y):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    (line,) = ax.plot(x, y, color=dataset.color, linewidth=dataset.linewidth, linestyle=dataset.linestyle,
                      alpha=dataset.alpha, label=_legend(dataset))
    places = [(px, py, text) for px, py, text in zip(x, y, _texts(dataset, VALUE_COL, x.size))
              if text and np.isfinite(px) and np.isfinite(py)]
    if places:
        ax.add_artist(ValueLabels(places, dataset.color, dataset.alpha))
    if np.nanmin(y, initial=0.0) < 0:       # 線の下に値が入る余白
        _reserve(ax, x, np.nanmin(y) * 3.2)
    return line


def draw_peaks(dataset, ax, x, y):
    x, y = np.asarray(x, dtype=float), np.asarray(y, dtype=float)
    ok = np.isfinite(x) & np.isfinite(y)
    texts = [t for t, keep in zip(_texts(dataset, LABEL_COL, x.size), ok) if keep]
    # 自動の表示範囲と凡例のための、見えない点。ラベルの分だけ上を空ける
    (points,) = ax.plot(x[ok], y[ok], linestyle="none", marker="none", color=dataset.color, label=_legend(dataset))
    if ok.any():
        _reserve(ax, x[ok], max(y[ok].max(), _tallest(ax)) * 1.35)
        ax.add_artist(PeakLabels(x[ok], y[ok], texts, dataset.color, dataset.alpha,
                                 0 if dataset.linestyle in _NO_LINE else dataset.linewidth))
    return points


def _tallest(ax):
    """もう描いてある曲線のいちばん高い所。ラベルを付けていない高いピークにも、ラベルを重ねない。"""
    tops = [np.nanmax(line.get_ydata()) for line in ax.lines if len(line.get_ydata()) > 2]
    return max((float(t) for t in tops if np.isfinite(t)), default=0.0)


def _reserve(ax, x, y):
    ax.plot([np.nanmean(x)], [y], linestyle="none", marker="none", label="_nolegend_")


class _Labels(Artist):
    """重ならない置き方は画面の上の大きさで決まるので、描くときに計算する文字(拡大や書き出しの大きさが変わっても重ならない)。"""

    def __init__(self, color, alpha):
        super().__init__()
        self._color, self._strength = color, alpha
        self.set_in_layout(False)
        self.set_zorder(3)

    @allow_rasterization
    def draw(self, renderer):
        if self.get_visible():
            self._draw_labels(renderer, renderer.points_to_pixels(1.0))
        self.stale = False

    def _draw_labels(self, renderer, point):
        raise NotImplementedError

    def _put(self, artist, renderer):
        artist.set_transform(IdentityTransform())
        artist.set_figure(self.get_figure(root=True))
        artist.set_clip_box(self.axes.bbox)
        artist.draw(renderer)


class ValueLabels(_Labels):
    """積分の値。曲線の終わりの上(0 より下なら線の下)に置き、前に置いた値と重なるものは1段ずつ離す。"""

    def __init__(self, places, color, alpha):
        super().__init__(color, alpha)
        self._places = places

    def _draw_labels(self, renderer, point):
        box, line = self.axes.bbox, (FONT_SIZE + 2) * point
        pixels = self.axes.transData.transform([(x, y) for x, y, _t in self._places])
        placed = []
        for (px, py), (_x, y, text) in sorted(zip(pixels.tolist(), self._places), key=lambda p: p[0][0]):
            if not box.x0 <= px <= box.x1:
                continue
            half = (0.32 * FONT_SIZE * len(text) + 2) * point
            px = min(max(px, box.x0 + half), box.x1 - half)
            step = -line if y < 0 else line
            low = py - line - 2 * point if y < 0 else py + 3 * point        # 文字の下端
            while any(abs(px - qx) < half + other and abs(low - q) < line for qx, q, other in placed):
                low += step
            placed.append((px, low, half))
            self._put(Text(px, low, text, ha="center", va="bottom", fontsize=FONT_SIZE, color=self._color,
                           alpha=self._strength), renderer)


class PeakLabels(_Labels):
    """枠の上端に並べる縦書きのラベル。重ならないように左右へ逃がし、引き出し線でピークと結ぶ。"""

    def __init__(self, x, y, texts, color, alpha, linewidth):
        super().__init__(color, alpha)
        self._x, self._y, self._labels, self._linewidth = x, y, texts, linewidth

    def _draw_labels(self, renderer, point):
        box = self.axes.bbox
        pixels = self.axes.transData.transform(np.column_stack([self._x, self._y]))
        shown = sorted((px, py, t) for (px, py), t in zip(pixels.tolist(), self._labels)
                       if box.x0 <= px <= box.x1 and t)
        if not shown:
            return
        places = spread([p[0] for p in shown], (FONT_SIZE + 1.5) * point, box.x0 + 7 * point, box.x1 - 7 * point)
        longest = max(len(t) for _x, _y, t in shown)
        bottom = box.y1 - 4 * point - longest * 0.64 * FONT_SIZE * point        # 文字の下端
        look = {"color": self._color, "linewidth": 0.7}
        for place, (px, py, text) in zip(places, shown):
            self._put(Text(place, bottom, text, rotation=90, ha="center", va="bottom", fontsize=FONT_SIZE,
                           color=self._color, alpha=self._strength), renderer)
            if self._linewidth <= 0:
                continue
            end = bottom - 19 * point
            self._put(Line2D([place, place, px, px], [bottom - 2 * point, bottom - 6 * point, bottom - 15 * point, end],
                             alpha=self._strength, **look), renderer)
            low = max(py + 3 * point, box.y0)
            if low < end:
                self._put(Line2D([px, px], [end, low], alpha=self._strength * 0.35, **look), renderer)


def spread(positions, gap, low, high):
    """並んだ位置を、間隔が gap 以上になるように動かす(動かす量の二乗和が最小。low〜high に収める)。"""
    x = np.asarray(positions, dtype=float)
    count = x.size
    if not count:
        return x
    gap = min(gap, (high - low) / max(count - 1, 1))
    offsets = np.arange(count) * gap
    blocks = []         # [平均, 個数]。隣より小さい平均が来たらまとめる(単調回帰)
    for value in x - offsets:
        blocks.append([value, 1])
        while len(blocks) > 1 and blocks[-2][0] > blocks[-1][0]:
            v, n = blocks.pop()
            w, m = blocks[-1]
            blocks[-1] = [(v * n + w * m) / (n + m), n + m]
    level = np.concatenate([np.full(n, v) for v, n in blocks])
    return np.clip(level, low, high - offsets[-1]) + offsets

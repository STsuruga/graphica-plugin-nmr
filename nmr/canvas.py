"""スペクトルと全体図。位相を動かす間も遅れないように、matplotlib ではなく QPainter で直接描く。"""
import math

import numpy as np
from graphica.plugin import ui
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QMenu, QSizePolicy, QWidget

from .buttons import load_icon
from .measurement import format_ppm
from .plot_types import spread
from .process import running_integral

AXIS = 26           # 目盛りの帯
BELOW = 40          # 0 の線の下。積分の値を書く
ABOVE = 78          # いちばん高いピークの上。ピークのラベルを書く
PICK = 8            # クリックで拾う幅(px)
#            明るい配色   暗い配色
_COLORS = {"spectrum": ("#1D4E9E", "#7FB2F5"), "integral": ("#1A7F55", "#5BD39A"),
           "peak": ("#A33A2B", "#F1857C"), "baseline": ("#B8640A", "#F0A94B")}


def is_dark():
    return QColor(ui.theme_color("surface")).lightness() < 128


def color(name, alpha=255):
    result = QColor(_COLORS[name][is_dark()] if name in _COLORS else ui.theme_color(name))
    result.setAlpha(alpha)
    return result


def tick_step(width):
    step = 10.0 ** math.floor(math.log10(width / 6))
    return next(k * step for k in (1, 2, 5, 10) if width / (k * step) <= 11)


def trace(y, first, last, width, to_y, ratio=1.0):
    """点 first〜last を幅 width に描く折れ線。1px に何点も入るときは、px ごとの最小と最大だけを残す。"""
    per_pixel = (last - first) / width
    if per_pixel * 2 < ratio * 3:
        lo, hi = max(0, math.floor(first)), min(y.size - 1, math.ceil(last))
        index = np.arange(lo, hi + 1)
        xs, values = (index - first) / per_pixel, y[lo:hi + 1]
    else:
        columns = int(width * ratio)
        edges = np.floor(first + np.arange(columns + 1) * (last - first) / columns).astype(int)
        inside = (edges[:-1] >= 0) & (edges[:-1] < y.size)
        starts = edges[:-1][inside]
        if not starts.size:
            return QPolygonF()
        part = y[:min(y.size, edges[-1] + 1)]
        low, high = np.minimum.reduceat(part, starts), np.maximum.reduceat(part, starts)
        pairs = np.stack([low, high], axis=1)
        pairs[1::2] = pairs[1::2, ::-1]         # 往復させて、隣の px と短い線でつなぐ
        xs, values = np.repeat(np.flatnonzero(inside) / ratio, 2), pairs.ravel()
    ys = np.clip(to_y(values), -1e4, 1e4)
    return QPolygonF([QPointF(px, py) for px, py in zip(xs.tolist(), ys.tolist())])


class Plot(QWidget):
    def __init__(self, editor, parent=None):
        super().__init__(parent)
        self.editor = editor
        self.setMouseTracking(True)
        font = self.font()
        font.setPixelSize(12)
        self.setFont(font)
        for signal in (editor.changed, editor.moved, editor.viewed):
            signal.connect(self.update)

    def _painter(self):
        painter = QPainter(self)
        painter.fillRect(self.rect(), color("surface"))
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setFont(self.font())
        return painter


class SpectrumCanvas(Plot):
    hovered = Signal(str)

    def __init__(self, editor, parent=None):
        super().__init__(editor, parent)
        self.setMinimumSize(320, 260)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._drag = None           # {"kind", "x", "y", ...}
        self._box = None            # (x0, y0, x1, y1) 描いている途中の囲み

    # ---------------------------------------------------------------- 座標
    @property
    def axis_y(self):
        return self.height() - AXIS

    @property
    def base_y(self):
        return self.axis_y - BELOW

    def x_of(self, ppm):
        left, right = self.editor.run.view
        return (left - ppm) / (left - right) * self.width()

    def ppm_at(self, x):
        left, right = self.editor.run.view
        return left - x / self.width() * (left - right)

    def x_of_index(self, index):
        return self.x_of(self.editor.m.ppm(index))

    def index_at(self, x):
        return float(self.editor.m.index(self.ppm_at(x)))

    def _unit(self):
        return max(self.base_y - ABOVE, 40) * self.editor.run.zoom / self.editor.scale

    def y_of(self, value):
        return self.base_y - value * self._unit()

    def value_at(self, y):
        return (self.base_y - y) / self._unit()

    def _reach(self):
        left, right = self.editor.run.view
        return PICK * (left - right) / self.editor.m.step / self.width()

    # ---------------------------------------------------------------- 描く
    def paintEvent(self, _event):
        painter = self._painter()
        if self.editor.m is None:
            painter.end()
            return
        mode, width = self.editor.mode, self.width()
        painter.save()
        painter.setClipRect(0, 0, width, self.axis_y)
        painter.setPen(color("text_muted", 90))
        painter.drawLine(QPointF(0, self.base_y + 0.5), QPointF(width, self.base_y + 0.5))
        if mode in ("view", "int"):
            self._paint_integrals(painter)
        painter.setPen(QPen(color("spectrum"), 1))
        m = self.editor.m
        painter.drawPolyline(trace(m.y, self.index_at(0), self.index_at(width), width, self.y_of,
                                   self.devicePixelRatioF()))
        if mode in ("view", "peak"):
            self._paint_peaks(painter)
        if mode == "phase":
            self._paint_marker(painter, m.state["pivot"], "基準")
        elif mode == "cal" and self.editor.picked is not None:
            self._paint_marker(painter, self.editor.picked, f"{float(m.ppm(self.editor.picked)):.3f}")
        elif mode == "base":
            self._paint_baseline(painter)
        if self._box is not None:
            self._paint_box(painter)
        painter.restore()
        self._paint_axis(painter)
        painter.end()

    def _paint_axis(self, painter):
        y, width = self.axis_y, self.width()
        left, right = self.editor.run.view
        painter.setPen(color("text_muted"))
        painter.drawLine(QPointF(0, y + 0.5), QPointF(width, y + 0.5))
        step = tick_step(left - right)
        digits = max(0, -math.floor(math.log10(step) + 1e-9))
        ticks = [k * step for k in range(math.ceil(right / step), math.floor(left / step) + 1)]
        for value in ticks:
            x = self.x_of(value)
            painter.drawLine(QPointF(x, y), QPointF(x, y + 5))
        painter.setPen(color("text_secondary"))
        for value in ticks:
            x = self.x_of(value)
            if 14 < x < width - 46:
                painter.drawText(QRectF(x - 40, y + 5, 80, AXIS - 6), Qt.AlignmentFlag.AlignCenter,
                                 format_ppm(value, digits))
        painter.drawText(QRectF(width - 46, y + 5, 40, AXIS - 6),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "ppm")

    def _paint_integrals(self, painter):
        m, width, base = self.editor.m, self.width(), self.base_y
        ranges, values = m.state["integrals"], m.integral_values()
        if not ranges:
            return
        editing = self.editor.mode == "int"
        tallest = max(map(abs, values)) or 1.0
        height = (base - ABOVE) * 0.42
        reference = m.state["reference"]
        previous, level = -1e9, 0
        for k in sorted(range(len(ranges)), key=lambda k: ranges[k][0]):
            a, b = ranges[k]
            xa, xb = self.x_of_index(a), self.x_of_index(b)
            if xb < -40 or xa > width + 40:
                continue
            if editing:
                painter.fillRect(QRectF(xa, 0, xb - xa, base), color("accent", 26))
                painter.setPen(color("accent_fg", 90))
                painter.drawLine(QPointF(xa, 0), QPointF(xa, base))
                painter.drawLine(QPointF(xb, 0), QPointF(xb, base))
            painter.setPen(QPen(color("integral"), 1.4))
            index, part = running_integral(m.y, a, b)
            xs = self.x_of_index(index)
            ys = base - 14 - height * values[k] / tallest * part
            painter.drawPolyline(QPolygonF([QPointF(px, py) for px, py in zip(xs.tolist(), ys.tolist())]))
            painter.drawPolyline(QPolygonF([QPointF(xa, base + 7), QPointF(xa, base + 12),
                                            QPointF(xb, base + 12), QPointF(xb, base + 7)]))
            middle = (xa + xb) / 2
            level = 1 - level if middle - previous < 36 else 0      # 近い値は2段に分ける
            previous = middle
            mark = " *" if editing and reference and reference[0] == k else ""
            painter.drawText(QRectF(middle - 60, base + 13 + level * 13, 120, 14), Qt.AlignmentFlag.AlignCenter,
                             f"{values[k]:.2f}{mark}")

    def _paint_peaks(self, painter):
        m, width = self.editor.m, self.width()
        shown = sorted((float(self.x_of_index(p)), p) for p in m.state["peaks"])
        shown = [(x, p) for x, p in shown if 0 <= x <= width]
        chosen = self.editor.selection if self.editor.mode == "peak" else ()
        places = spread([x for x, _p in shown], 14, 8, width - 8)
        font = painter.font()
        for place, (x, p) in zip(places, shown):
            on = p in chosen
            name = "accent_fg" if on else "peak"
            painter.setPen(QPen(color(name, 200), 2 if on else 1))
            painter.drawPolyline(QPolygonF([QPointF(place, 50), QPointF(place, 55), QPointF(x, 66), QPointF(x, 70)]))
            painter.setPen(QPen(color(name, 200 if on else 72), 2 if on else 1))
            painter.drawLine(QPointF(x, 70), QPointF(x, max(70.0, min(self.base_y - 6, self.y_of(m.height(p)) - 4))))
            painter.setPen(color(name))
            font.setBold(on)
            painter.setFont(font)
            painter.save()
            painter.translate(place, 47)
            painter.rotate(-90)
            painter.drawText(QRectF(0, -8, 60, 16), Qt.AlignmentFlag.AlignVCenter, format_ppm(m.ppm(p), m.digits))
            painter.restore()
        font.setBold(False)
        painter.setFont(font)

    def _paint_marker(self, painter, index, text):
        x = float(self.x_of_index(index))
        painter.setPen(color("peak"))
        painter.drawLine(QPointF(x, 20), QPointF(x, self.axis_y))
        right = x > self.width() - 60
        align = Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft
        painter.drawText(QRectF(x - 105 if right else x + 5, 20, 100, 16), align, text)

    def _paint_baseline(self, painter):
        m = self.editor.m
        b = m.state["baseline"]
        if b["applied"]:
            return
        curve = m.baseline_curve()
        if curve is None:
            return
        painter.setPen(QPen(color("baseline"), 1.8))
        painter.drawPolyline(trace(curve, self.index_at(0), self.index_at(self.width()), self.width(), self.y_of))
        if b["kind"] == "points":
            painter.setPen(QPen(color("baseline"), 2))
            painter.setBrush(color("surface"))
            for index, value in b["points"]:
                painter.drawEllipse(QPointF(self.x_of_index(index), self.y_of(value)), 5, 5)
            painter.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_box(self, painter):
        x0, y0, x1, y1 = self._box
        x0, x1 = sorted((x0, x1))
        y0, y1 = sorted((y0, y1))
        deleting = self._drag is not None and self._drag.get("delete")
        name = "peak" if deleting else "accent"
        if self._drag is None or self._drag["kind"] != "peak" or deleting:
            y0, y1 = 0, self.axis_y
        painter.fillRect(QRectF(x0, y0, x1 - x0, y1 - y0), color(name, 40))
        painter.setPen(color("peak" if deleting else "accent_fg"))
        painter.drawRect(QRectF(x0 + 0.5, y0 + 0.5, x1 - x0, y1 - y0))

    # ---------------------------------------------------------------- 当たり判定
    def _edge_at(self, x):
        if self.editor.mode != "int":
            return None
        near = [(abs(self.x_of_index(i) - x), k, side)
                for k, r in enumerate(self.editor.m.state["integrals"]) for side, i in enumerate(r)]
        near = min(near, default=None)
        return near[1:] if near and near[0] < 7 else None

    def _integral_at(self, x):
        if self.editor.mode != "int":
            return None
        i = self.index_at(x)
        return next((k for k, (a, b) in enumerate(self.editor.m.state["integrals"]) if a <= i <= b), None)

    def _baseline_point_at(self, x, y):
        b = self.editor.m.state["baseline"]
        if self.editor.mode != "base" or b["kind"] != "points" or b["applied"]:
            return None
        return next((k for k, (i, v) in enumerate(b["points"])
                     if math.hypot(self.x_of_index(i) - x, self.y_of(v) - y) < 9), None)

    def _peak_at(self, x):
        near = min(((abs(self.x_of_index(p) - x), p) for p in self.editor.m.state["peaks"]), default=None)
        return near[1] if near and near[0] < 6 else None

    # ---------------------------------------------------------------- マウス
    def mousePressEvent(self, event):
        if self.editor.m is None or event.button() != Qt.MouseButton.LeftButton:
            return
        x, y, mode = event.position().x(), event.position().y(), self.editor.mode
        on_axis = y > self.axis_y
        edge = None if on_axis else self._edge_at(x)
        point = None if on_axis else self._baseline_point_at(x, y)
        if edge is not None:
            self.editor.begin()
            self._drag = {"kind": "edge", "edge": edge, "x": x, "y": y}
        elif point is not None:
            self.editor.begin()
            self._drag = {"kind": "point", "point": point, "x": x, "y": y}
        else:
            kind = mode if mode in ("int", "peak") and not on_axis else "zoom"
            shift = bool(event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
            self._drag = {"kind": kind, "x": x, "y": y, "axis": on_axis, "delete": kind == "peak" and shift}

    def mouseMoveEvent(self, event):
        m = self.editor.m
        if m is None:
            return
        x, y = event.position().x(), event.position().y()
        self.hovered.emit(f"{format_ppm(self.ppm_at(x), 3)} ppm" if self.rect().contains(event.position().toPoint())
                          else "")
        drag = self._drag
        if drag is None:
            self._set_cursor(x, y)
        elif drag["kind"] == "edge":
            m.move_edge(*drag["edge"], self.index_at(x))
            self.editor.moved.emit()
        elif drag["kind"] == "point":
            m.state["baseline"]["points"][drag["point"]] = [
                float(np.clip(self.index_at(x), 0, m.size - 1)), float(self.value_at(y))]
            self.editor.moved.emit()
        elif self._box is not None or abs(x - drag["x"]) > 4:
            self._box = (drag["x"], drag["y"], min(max(x, 0.0), self.width()), y)
            self.update()

    def _set_cursor(self, x, y):
        shape = Qt.CursorShape.ArrowCursor
        if y <= self.axis_y:
            if self._edge_at(x) is not None:
                shape = Qt.CursorShape.SizeHorCursor
            elif self._baseline_point_at(x, y) is not None:
                shape = Qt.CursorShape.SizeAllCursor
            elif self.editor.mode != "view":
                shape = Qt.CursorShape.CrossCursor
        self.setCursor(shape)

    def mouseReleaseEvent(self, event):
        drag, box = self._drag, self._box
        if drag is None or event.button() != Qt.MouseButton.LeftButton:
            return
        self._drag = self._box = None
        if drag["kind"] in ("edge", "point"):
            self.editor.finish()
            return
        if box is None:
            self._click(event.position().x(), event.modifiers(), drag["axis"])
        elif abs(box[2] - box[0]) > 4:
            self._boxed(drag, box)
        self.update()

    def _boxed(self, drag, box):
        x0, x1 = sorted((box[0], box[2]))
        a, b = self.index_at(x0), self.index_at(x1)
        if drag["kind"] == "zoom":
            self.editor.set_view(self.ppm_at(x0), self.ppm_at(x1))
        elif drag["kind"] == "int":
            self.editor.edit(self.editor.m.add_integral, a, b)
        elif drag["delete"]:
            self.editor.remove_peaks(self.editor.m.peaks_between(a, b))
        else:
            self.editor.pick_box(a, b, self.value_at(max(box[1], box[3])))

    def _click(self, x, modifiers, on_axis):
        editor, m = self.editor, self.editor.m
        if on_axis:
            return
        index = self.index_at(x)
        if not 0 <= index <= m.size - 1:
            return
        if editor.mode == "phase":
            editor.set_pivot(round(m.nearest_top(index, self._reach())))
        elif editor.mode == "cal":
            editor.picked = m.nearest_top(index, self._reach())
            editor.changed.emit()
        elif editor.mode == "base" and editor.baseline_tool == "points":
            editor.add_baseline_point(index)
        elif editor.mode == "peak":
            peak = self._peak_at(x)
            if peak is None:
                editor.selection.clear()
                editor.edit(m.add_peak, m.nearest_top(index, self._reach()))
                return
            if modifiers & Qt.KeyboardModifier.ControlModifier:
                editor.selection ^= {peak}
            else:
                editor.selection = set() if editor.selection == {peak} else {peak}
            editor.changed.emit()

    def mouseDoubleClickEvent(self, event):
        if self.editor.m is None or event.button() != Qt.MouseButton.LeftButton:
            return
        if self.editor.mode in ("view", "phase", "cal") or event.position().y() > self.axis_y:
            self.editor.show_all()
        else:
            self.mousePressEvent(event)         # 続けて2回クリックしたのと同じ

    def leaveEvent(self, event):
        self.hovered.emit("")
        super().leaveEvent(event)

    def cancel_drag(self):
        """Esc。端や点を動かしている途中なら、動かす前に戻す。"""
        drag, self._drag, self._box = self._drag, None, None
        if drag and drag["kind"] in ("edge", "point"):
            self.editor.cancel()
        self.update()
        return drag is not None

    def wheelEvent(self, event):
        editor = self.editor
        if editor.m is None:
            return
        delta = event.angleDelta().y() or event.angleDelta().x()
        factor = math.exp(delta * 0.0016)
        left, right = editor.run.view
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            at = self.ppm_at(event.position().x())
            editor.set_view(at + (left - at) / factor, at - (at - right) / factor)
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            move = delta * (left - right) / 1200
            editor.set_view(left + move, right + move)
        else:
            editor.set_zoom(editor.run.zoom * factor)
        event.accept()

    # ---------------------------------------------------------------- 右クリック
    def menu_items(self, x, y):
        """[(文字, アイコン, 呼ぶもの)]。"""
        editor, m = self.editor, self.editor.m
        items = []
        k = self._integral_at(x)
        if k is not None:
            items += [("ここで分ける", "cut", lambda: editor.edit(m.split_integral, k, self.index_at(x))),
                      ("基準にする", "star", lambda: editor.edit(m.set_reference, k)),
                      ("この範囲を消す", "trash", lambda: editor.edit(m.remove_integrals, [k]))]
        point = self._baseline_point_at(x, y)
        if point is not None:
            items.append(("この点を消す", "trash", lambda: editor.remove_baseline_point(point)))
        if editor.mode == "peak":
            peak = self._peak_at(x)
            if peak is not None:
                items.append(("このピークを消す", "trash", lambda: editor.remove_peaks([peak])))
            if editor.visible_peaks():
                items.append(("見えている範囲のピークを消す", "eraser",
                              lambda: editor.remove_peaks(editor.visible_peaks())))
        items.append(("全体を表示", "arrows-maximize", editor.show_all))
        return items

    def contextMenuEvent(self, event):
        if self.editor.m is None or self._drag is not None:
            return
        menu = QMenu(self)
        for text, icon, action in self.menu_items(event.pos().x(), event.pos().y()):
            menu.addAction(load_icon(icon, ui.theme_color("text_secondary")), text, action)
        menu.exec(event.globalPos())
        menu.deleteLater()


class OverviewBar(Plot):
    """全体図。見えている範囲を枠で示し、ドラッグで動かす。"""

    def __init__(self, editor, parent=None):
        super().__init__(editor, parent)
        self.setFixedHeight(46)
        self.setCursor(Qt.CursorShape.OpenHandCursor)

    def paintEvent(self, _event):
        painter = self._painter()
        m = self.editor.m
        if m is not None:
            width, height = self.width(), self.height()
            unit = (height - 12) / self.editor.scale
            painter.setPen(QPen(color("text_muted"), 1))
            painter.drawPolyline(trace(m.y, 0, m.size - 1, width, lambda v: np.clip(height - 7 - v * unit, 1, height),
                                       self.devicePixelRatioF()))
            high, low = m.full_range()
            left, right = ((high - p) / (high - low) * width for p in self.editor.run.view)
            box = QRectF(left + 0.5, 1.5, max(right - left - 1, 2), height - 3)
            painter.fillRect(box, color("accent", 34))
            painter.setPen(color("accent_fg"))
            painter.drawRect(box)
        painter.end()

    def mousePressEvent(self, event):
        self.mouseMoveEvent(event)

    def mouseMoveEvent(self, event):
        m = self.editor.m
        if m is None or not event.buttons() & Qt.MouseButton.LeftButton:
            return
        high, low = m.full_range()
        center = high - event.position().x() / self.width() * (high - low)
        left, right = self.editor.run.view
        self.editor.set_view(center + (left - right) / 2, center - (left - right) / 2)

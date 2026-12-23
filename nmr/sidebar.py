"""右の欄。モードごとに1ページあり、どれも Editor の今の状態を映す(refresh)。"""
from graphica.plugin import ui
from PySide6.QtCore import QEvent, QItemSelection, QItemSelectionModel, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout,
    QHeaderView, QLabel, QMenu, QScrollArea, QStackedWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from .buttons import IconButton, SegmentedChoice, load_icon, mix
from .editor import MODES, PHASE_SPEEDS
from .measurement import format_ppm
from .references import nucleus_label, references, solvent_label

WIDTH = 276
BASELINE_NAMES = {"none": "なし", "auto": "自動", "points": "点", "terms": "係数"}


def signed(value, digits=3):
    text = format_ppm(value, digits)
    return f"+{text}" if value > 0 and float(text) else text


# ---------------------------------------------------------------- 部品
class Text(QLabel):
    """色をテーマに合わせる文字。role は theme_color の名前。"""

    def __init__(self, text="", role="text_secondary", size=None, bold=False):
        super().__init__(text)
        self._role, self._style = role, None
        self._extra = (f" font-size: {size}px;" if size else "") + (" font-weight: 600;" if bold else "")
        self.setWordWrap(True)
        self._apply()

    def _apply(self):
        style = f"QLabel {{ color: {ui.theme_color(self._role)};{self._extra} background: transparent; }}"
        if style != self._style:
            self._style = style         # setStyleSheet も changeEvent を呼ぶので、先に覚える
            self.setStyleSheet(style)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange):
            self._apply()


class NumberBox(QDoubleSpinBox):
    """数値の欄。入力を終えたときだけ entered を出す。選んでいないときのホイールでは変わらない。"""

    entered = Signal(float)

    def __init__(self, low, high, digits, step, name, suffix=""):
        super().__init__()
        self.setRange(low, high)
        self.setDecimals(digits)
        self.setSingleStep(step)
        self.setSuffix(suffix)
        self.setAccessibleName(name)
        self.setKeyboardTracking(False)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.setFixedWidth(104)
        self.valueChanged.connect(self.entered)

    def show_value(self, value):
        if not (self.hasFocus() and self.lineEdit().isModified()):
            with QSignalBlocker(self):
                self.setValue(value)

    def wheelEvent(self, event):
        if self.hasFocus():
            super().wheelEvent(event)
        else:
            event.ignore()

    def keyPressEvent(self, event):
        super().keyPressEvent(event)
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.clearFocus()       # 続けて Ctrl+Z を押したとき、文字ではなく操作を元に戻す


class Knob(QWidget):
    """押したまま上下に動かして値を変えるボタン(TopSpin の 0 と 1)。Shift で細かく。矢印キーも使える。"""

    started = Signal()
    turned = Signal(float)      # 動かした量(px)
    finished = Signal()

    def __init__(self, title, name, height=62, title_size=20):
        super().__init__()
        self._title, self._size, self._value = title, title_size, ""
        self._y = None
        self.setAccessibleName(name)
        self.setToolTip("押したまま上下に動かす(Shift で細かく)")
        self.setFixedHeight(height)
        self.setMinimumWidth(40)
        self.setCursor(Qt.CursorShape.SizeVerCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)

    def show_value(self, text):
        if text != self._value:
            self._value = text
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        active = self._y is not None
        amount = 0.17 if self.underMouse() else 0.10
        painter.setBrush(QColor(mix("accent", "surface", 1) if active else mix("text_secondary", "surface", amount)))
        painter.setPen(QColor(ui.theme_color("accent")) if self.hasFocus() else Qt.PenStyle.NoPen)
        painter.drawRoundedRect(self.rect().adjusted(1, 1, -1, -1), 8, 8)
        font = self.font()
        font.setPixelSize(self._size)
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(ui.theme_color("on_accent" if active else "text_primary")))
        middle = round(self.height() * 0.56)
        painter.drawText(0, 4, self.width(), middle - 4, Qt.AlignmentFlag.AlignCenter, self._title)
        font.setPixelSize(12 if self._size > 16 else 11)
        font.setBold(False)
        painter.setFont(font)
        painter.setPen(QColor(ui.theme_color("on_accent" if active else "text_secondary")))
        painter.drawText(0, middle, self.width(), self.height() - middle - 5, Qt.AlignmentFlag.AlignCenter,
                         self._value)
        painter.end()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._y = event.globalPosition().y()
            self.started.emit()
            self.update()

    def mouseMoveEvent(self, event):
        if self._y is None:
            return
        y = event.globalPosition().y()
        delta, self._y = self._y - y, y
        if delta:
            self.turned.emit(delta * _fineness(event))

    def mouseReleaseEvent(self, event):
        if self._y is not None and event.button() == Qt.MouseButton.LeftButton:
            self._y = None
            self.finished.emit()
            self.update()

    def keyPressEvent(self, event):
        step = 2.5 * ((event.key() == Qt.Key.Key_Up) - (event.key() == Qt.Key.Key_Down))
        if not step:
            super().keyPressEvent(event)
            return
        self.started.emit()
        self.turned.emit(step * _fineness(event))
        self.finished.emit()


def _fineness(event):
    return 0.1 if event.modifiers() & Qt.KeyboardModifier.ShiftModifier else 1.0


class Table(QTableWidget):
    def __init__(self, headers):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.verticalHeader().hide()
        self.verticalHeader().setDefaultSectionSize(27)
        self.setShowGrid(False)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMinimumHeight(170)
        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for column in range(len(headers)):
            self.horizontalHeaderItem(column).setTextAlignment(_side(column))

    def show_rows(self, rows):
        """rows は [(元の番号, 文字, 文字, ...)]。"""
        self.setRowCount(len(rows))
        for r, (key, *texts) in enumerate(rows):
            for c, text in enumerate(texts):
                item = self.item(r, c)
                if item is None:
                    item = QTableWidgetItem()
                    item.setTextAlignment(_side(c))
                    self.setItem(r, c, item)
                item.setText(text)
                item.setData(Qt.ItemDataRole.UserRole, key)

    def key(self, row):
        return self.item(row, 0).data(Qt.ItemDataRole.UserRole)


def _side(column):
    side = Qt.AlignmentFlag.AlignRight if column else Qt.AlignmentFlag.AlignLeft
    return side | Qt.AlignmentFlag.AlignVCenter


# ---------------------------------------------------------------- ページ
class Page(QWidget):
    title = ""

    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.box = QVBoxLayout(self)
        self.box.setContentsMargins(14, 12, 14, 14)
        self.box.setSpacing(8)
        self.box.addWidget(Text(self.title, "text_primary", 14, True))
        self.build()

    def build(self):
        raise NotImplementedError

    def refresh(self):
        raise NotImplementedError

    def heading(self, text):
        self.box.addSpacing(8)
        self.box.addWidget(Text(text, size=12, bold=True))

    def row(self, *widgets, stretch=True):
        line = QHBoxLayout()
        line.setSpacing(6)
        for w in widgets:
            line.addWidget(w, 1 if stretch else 0)
        self.box.addLayout(line)
        return line

    def labeled(self, text, widget):
        holder = QWidget()
        line = QHBoxLayout(holder)
        line.setContentsMargins(0, 0, 0, 0)
        line.addWidget(Text(text, "text_primary"), 1)
        line.addWidget(widget)
        self.box.addWidget(holder)
        return holder

    def facts(self, names):
        """「名前 … 値」の並び。値のラベルを返す。"""
        grid = QGridLayout()
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(4)
        grid.setColumnStretch(1, 1)
        values = []
        for r, name in enumerate(names):
            label, value = Text(name), Text("", "text_primary")
            label.setWordWrap(False)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignTop)
            grid.addWidget(label, r, 0, Qt.AlignmentFlag.AlignTop)
            grid.addWidget(value, r, 1)
            values.append(value)
        self.box.addLayout(grid)
        return values


class ViewPage(Page):
    title = "測定"

    def build(self):
        self.info = self.facts(["核種", "溶媒", "実験番号", "点数"])
        self.heading("かけた補正")
        self.done = self.facts(["位相", "ベースライン", "化学シフト", "積分", "ピーク"])
        self.box.addSpacing(4)
        self.note = Text()
        self.box.addWidget(self.note)
        self.reset = IconButton("TopSpin の状態に戻す", "restore", self.editor.reset)
        self.box.addWidget(self.reset)
        self.box.addStretch(1)

    def refresh(self):
        m = self.editor.m
        raw, s = m.raw, m.state
        texts = [f"{nucleus_label(raw.nucleus)}({raw.frequency:.1f} MHz)", solvent_label(raw.solvent) or "—",
                 f"{raw.expno} / {raw.procno}", f"{raw.size}"]
        for label, text in zip(self.info, texts):
            label.setText(text)
        b = s["baseline"]
        base = BASELINE_NAMES[b["kind"]] if b["applied"] else "なし"
        if b["applied"] and b["kind"] == "points":
            base += f"({len(b['points'])} 個)"
        texts = [f"{s['p0']:.1f}° / {s['p1']:.1f}°" if s["p0"] or s["p1"] else "なし", base,
                 f"{signed(s['shift'])} ppm" if s["shift"] else "なし",
                 f"{len(s['integrals'])} 個", f"{len(s['peaks'])} 個"]
        for label, text in zip(self.done, texts):
            label.setText(text)
        note = "元の測定フォルダには書き込みません。補正はプロジェクトに保存され、いつでも戻せます。"
        if raw.imag_estimated:
            note += "\n虚部(1i)が無いため、位相は実部から計算した虚部で補正します。"
        self.note.setText(note)
        self.reset.setEnabled(s != m.original)


class PhasePage(Page):
    title = "位相補正"

    def build(self):
        editor = self.editor
        self.knobs = [Knob("0", "0次の位相"), Knob("1", "1次の位相")]
        for order, (knob, rate) in enumerate(zip(self.knobs, (0.4, 0.8))):
            knob.started.connect(editor.begin)
            knob.turned.connect(lambda d, order=order, rate=rate: self._turn(order, d * rate))
            knob.finished.connect(editor.finish)
        self.row(*self.knobs)
        self.boxes = [NumberBox(-3600, 3600, 1, 0.5, name, "°") for name in ("0次の位相", "1次の位相")]
        for text, box in zip(("0次", "1次"), self.boxes):
            box.entered.connect(self._entered)
            self.labeled(text, box)
        self.row(*(IconButton(text, "rotate", lambda d=d: editor.edit(editor.m.turn, 0, d))
                   for text, d in (("−90°", -90), ("+90°", 90), ("180°", 180))))
        self.pivot, = self.facts(["基準のピーク"])
        self.box.addSpacing(4)
        self.row(IconButton("自動", "wand", editor.auto_phase),
                 IconButton("0 に戻す", "restore", lambda: editor.edit(editor.m.set_phase, 0, 0)))
        self.box.addSpacing(10)
        self.heading("「0」「1」を上に動かすと")
        self.direction = SegmentedChoice(["増える(+)", "減る(−)"], stretch=True)
        self.direction.chosen.connect(lambda k: editor.set_preference("phase_reversed", bool(k)))
        self.box.addWidget(self.direction)
        self.heading("「0」「1」の速さ")
        self.speed = SegmentedChoice(["¼", "½", "1", "2", "4"], stretch=True)
        self.speed.setToolTip("ふつうの速さに対する倍率。Shift を押している間は、さらに 1/10")
        self.speed.chosen.connect(lambda k: editor.set_preference("phase_speed", PHASE_SPEEDS[k]))
        self.box.addWidget(self.speed)
        self.box.addStretch(1)

    def _turn(self, order, degrees):
        self.editor.m.turn(order, degrees * self.editor.phase_speed * (-1 if self.editor.phase_reversed else 1))
        self.editor.moved.emit()

    def _entered(self):
        self.editor.edit(self.editor.m.set_phase, *(b.value() for b in self.boxes))

    def refresh(self):
        m = self.editor.m
        for knob, box, key in zip(self.knobs, self.boxes, ("p0", "p1")):
            knob.show_value(format_ppm(m.state[key], 1) + "°")
            box.show_value(m.state[key])
        self.direction.set_index(int(self.editor.phase_reversed))
        self.speed.set_index(PHASE_SPEEDS.index(self.editor.phase_speed))
        self.pivot.setText(f"{format_ppm(m.ppm(m.state['pivot']), m.digits + 1)} ppm")


class BaselinePage(Page):
    title = "ベースライン補正"
    TOOLS = ("points", "terms")

    def build(self):
        editor = self.editor
        self.heading("自動(5次の多項式)")
        self.box.addWidget(IconButton("自動", "wand", lambda: editor.edit(editor.m.auto_baseline)))
        self.heading("手動")
        self.tool = SegmentedChoice(["点", "係数"], stretch=True)
        self.tool.chosen.connect(self._choose_tool)
        self.box.addWidget(self.tool)
        self.points = Text()
        self.box.addWidget(self.points)
        self.terms = QWidget()
        line = QHBoxLayout(self.terms)
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(4)
        self.knobs = []
        for k, name in enumerate("ABCDE"):
            knob = Knob(name, f"係数 {name}", 52, 15)
            knob.started.connect(editor.begin)
            knob.turned.connect(lambda d, k=k: self._turn(k, d))
            knob.finished.connect(editor.finish)
            line.addWidget(knob)
            self.knobs.append(knob)
        self.box.addWidget(self.terms)
        self.apply = IconButton("この線を引く", "wave-sine", lambda: editor.apply_baseline(True))
        self.box.addWidget(self.apply)
        self.adjust = IconButton("線を直す", "wave-sine", lambda: editor.apply_baseline(False))
        self.box.addWidget(self.adjust)
        self.status = Text()
        self.box.addWidget(self.status)
        self.clear = IconButton("補正を消す", "trash", editor.clear_baseline)
        self.box.addWidget(self.clear)
        self.box.addStretch(1)

    def _choose_tool(self, index):
        self.editor.baseline_tool = self.TOOLS[index]
        self.refresh()

    def _turn(self, k, delta):
        editor = self.editor
        editor.turn_term(k, delta * editor.scale * 0.0006 / max(0.3, editor.run.zoom))
        editor.moved.emit()

    def refresh(self):
        editor, m = self.editor, self.editor.m
        b = m.state["baseline"]
        kind = b["kind"]
        self.tool.set_index(self.TOOLS.index(editor.baseline_tool))
        by_points = editor.baseline_tool == "points"
        self.points.setVisible(by_points)
        self.terms.setVisible(not by_points)
        count = len(b["points"]) if kind == "points" else 0
        self.points.setText(f"{count} 個の点" if count else "スペクトルの上をクリックして点を置きます。")
        for k, knob in enumerate(self.knobs):
            term = b["terms"][k] if kind == "terms" and k < len(b["terms"]) else 0.0
            knob.show_value(format_ppm(100 * term / editor.scale, 2 if abs(term) < editor.scale / 10 else 1))
        drafting = kind in self.TOOLS and not b["applied"]
        self.apply.setVisible(not (b["applied"] and kind in self.TOOLS))
        self.apply.setEnabled(drafting)
        self.adjust.setVisible(b["applied"] and kind in self.TOOLS)
        self.clear.setEnabled(kind != "none")
        self.status.setText("橙の線は、まだ引いていない下書きです。" if drafting
                            else f"いまの補正: {BASELINE_NAMES[kind]}")


class CalibrationPage(Page):
    title = "化学シフトの校正"

    def build(self):
        editor = self.editor
        self.auto = IconButton("自動", "wand", editor.auto_calibrate)
        self.box.addWidget(self.auto)
        self.heading("ピークを選んで合わせる")
        self.picked, = self.facts(["選んだピーク"])
        self.references = QComboBox()
        self.references.setAccessibleName("基準の一覧")
        self.references.activated.connect(self._reference_chosen)
        self.box.addWidget(self.references)
        self.value = NumberBox(-1000, 1000, 3, 0.01, "合わせる値", " ppm")
        self.fit = IconButton("合わせる", "ruler-2", lambda: editor.calibrate(self.value.value()))
        line = self.row(self.value, self.fit, stretch=False)
        line.setStretch(1, 1)
        self.box.addSpacing(6)
        self.shift, = self.facts(["いまのずらし量"])
        self.box.addWidget(Text("積分の範囲とピークも一緒に動きます。"))
        self.clear = IconButton("校正を戻す", "restore", editor.clear_calibration)
        self.box.addWidget(self.clear)
        self.box.addStretch(1)
        self._nucleus = None

    def _reference_chosen(self, index):
        ppm = self.references.itemData(index)
        if ppm is not None:
            self.value.setValue(ppm)

    def refresh(self):
        editor, m = self.editor, self.editor.m
        if self._nucleus != m.raw.nucleus:
            self._nucleus = m.raw.nucleus
            self.references.clear()
            self.references.addItem("一覧から選ぶ", None)
            for ref in references(m.raw.nucleus):
                self.references.addItem(f"{ref.label}  {ref.ppm:.2f}", ref.ppm)
        self.auto.setText(f"自動({m.solvent.label} {m.solvent.ppm:.2f})" if m.solvent else "自動(溶媒が分かりません)")
        self.auto.setEnabled(m.solvent is not None)
        has_peak = editor.picked is not None
        self.picked.setText(f"{format_ppm(m.ppm(editor.picked), 3)} ppm" if has_peak else "未選択")
        self.fit.setEnabled(has_peak)
        self.shift.setText(f"{signed(m.state['shift'])} ppm")
        self.clear.setEnabled(bool(m.state["shift"]))


class IntegralPage(Page):
    title = "積分"

    def build(self):
        editor = self.editor
        self.box.addWidget(IconButton("ピークの周りに自動で作る", "wand", editor.auto_integrals))
        self.empty = Text("まだ範囲がありません。スペクトルの上をドラッグして作ります。")
        self.box.addWidget(self.empty)
        self.table = Table(["範囲 (ppm)", "値", ""])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.table.setCursor(Qt.CursorShape.PointingHandCursor)
        self.table.cellClicked.connect(lambda r, _c: editor.edit(editor.m.set_reference, self.table.key(r)))
        self.table.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.table.customContextMenuRequested.connect(self._menu)
        self.box.addWidget(self.table, 1)
        self.value = NumberBox(0.01, 1e6, 2, 1, "基準の値")
        self.value.entered.connect(self._value_entered)
        self.value_row = self.labeled("基準の値", self.value)
        self.hint = Text("行をクリックすると、その範囲が基準になります。")
        self.box.addWidget(self.hint)
        self.clear = IconButton("すべて消す", "trash", editor.clear_integrals)
        self.box.addWidget(self.clear)
        self.tail = QWidget()
        self.box.addWidget(self.tail, 1)

    def _value_entered(self, value):
        reference = self.editor.m.state["reference"]
        if reference:
            self.editor.edit(self.editor.m.set_reference, reference[0], value)

    def _menu(self, pos):
        row = self.table.rowAt(pos.y())
        if row < 0:
            return
        k, menu = self.table.key(row), QMenu(self)
        ink = ui.theme_color("text_secondary")
        menu.addAction(load_icon("star", ink), "基準にする", lambda: self.editor.edit(self.editor.m.set_reference, k))
        menu.addAction(load_icon("trash", ink), "この範囲を消す",
                       lambda: self.editor.edit(self.editor.m.remove_integrals, [k]))
        menu.exec(self.table.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def refresh(self):
        m = self.editor.m
        ranges, reference = m.state["integrals"], m.state["reference"]
        for widget in (self.table, self.value_row, self.hint, self.clear):
            widget.setVisible(bool(ranges))
        for widget in (self.empty, self.tail):
            widget.setVisible(not ranges)
        values = m.integral_values()
        rows = []
        for k in sorted(range(len(ranges)), key=lambda k: ranges[k][0]):
            left, right = (format_ppm(m.ppm(i), m.digits) for i in ranges[k])
            rows.append((k, f"{left}–{right}", f"{values[k]:.2f}", "基準" if reference and reference[0] == k else ""))
        self.table.show_rows(rows)
        if reference:
            self.value.show_value(reference[1])


class PeakPage(Page):
    title = "ピーク検出"

    def build(self):
        editor = self.editor
        self.box.addWidget(IconButton("全体を自動で検出", "wand", editor.auto_peaks))
        self.percent = NumberBox(0.1, 100, 1, 0.5, "しきい値(最大に対する %)", " %")
        self.percent.entered.connect(self._percent_entered)
        self.labeled("しきい値(最大に対して)", self.percent)
        self.solvent = ui.make_switch(QCheckBox("溶媒のピークを除く"))
        self.solvent.setChecked(editor.skip_solvent)
        self.solvent.toggled.connect(lambda on: editor.set_preference("skip_solvent", on))
        self.box.addWidget(self.solvent)
        self.delete = IconButton("選択を消す", "eraser", lambda: editor.remove_peaks(editor.selection))
        self.clear = IconButton("すべて消す", "trash", lambda: editor.remove_peaks(editor.m.state["peaks"]))
        self.row(self.delete, self.clear)
        self.table = Table(["δ (ppm)", "強度 (%)"])
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.itemSelectionChanged.connect(self._selected)
        self.box.addWidget(self.table, 1)
        self.hint = Text("行は Ctrl / Shift で複数選べます。Delete で消します。")
        self.box.addWidget(self.hint)
        self.empty = Text("まだピークがありません。")
        self.box.addWidget(self.empty)
        self.tail = QWidget()
        self.box.addWidget(self.tail, 1)

    def _percent_entered(self, value):
        self.editor.run.percent = value

    def _selected(self):
        rows = {index.row() for index in self.table.selectionModel().selectedRows()}
        self.editor.selection = {self.table.key(r) for r in rows}
        self._show_count()
        self.editor.viewed.emit()

    def _show_count(self):
        count = len(self.editor.selection)
        self.delete.setText(f"選択を消す({count})" if count else "選択を消す")
        self.delete.setEnabled(bool(count))

    def refresh(self):
        editor, m = self.editor, self.editor.m
        self.percent.show_value(editor.percent)
        with QSignalBlocker(self.solvent):
            self.solvent.setChecked(editor.skip_solvent)
        self.solvent.setText(f"溶媒のピークを除く({m.solvent.label})" if m.solvent else "溶媒のピークを除く")
        self.solvent.setEnabled(m.solvent is not None)
        peaks = sorted(m.state["peaks"])
        for widget in (self.table, self.hint, self.delete, self.clear):
            widget.setVisible(bool(peaks))
        for widget in (self.empty, self.tail):
            widget.setVisible(not peaks)
        with QSignalBlocker(self.table):
            self.table.show_rows([(p, format_ppm(m.ppm(p), m.digits + 1), f"{100 * m.height(p) / m.top:.1f}")
                                  for p in peaks])
            model, chosen = self.table.model(), QItemSelection()
            for r, p in enumerate(peaks):
                if p in editor.selection:
                    chosen.select(model.index(r, 0), model.index(r, 1))
            self.table.selectionModel().select(chosen, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        self._show_count()


class SideBar(QStackedWidget):
    def __init__(self, editor):
        super().__init__()
        self.editor = editor
        self.setFixedWidth(WIDTH)
        self.pages = {}
        kinds = (ViewPage, PhasePage, BaselinePage, CalibrationPage, IntegralPage, PeakPage)
        for mode, kind in zip(MODES, kinds, strict=True):
            page = kind(editor)
            page.setObjectName("nmrPage")
            page.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.Shape.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(page)
            self.addWidget(area)
            self.pages[mode] = page
        empty = QWidget()               # 測定が無いとき
        empty.setObjectName("nmrPage")
        empty.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.addWidget(empty)
        editor.changed.connect(self.refresh)
        editor.moved.connect(self.refresh)
        self.refresh()

    def refresh(self):
        if self.editor.m is None:
            self.setCurrentIndex(self.count() - 1)
            return
        self.setCurrentIndex(MODES.index(self.editor.mode))
        self.pages[self.editor.mode].refresh()

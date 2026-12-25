"""「グラフに送る」の画面。左で送るものを選び、右で本体のグラフでの見え方を確かめる。"""
from graphica.plugin import ui
from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
from matplotlib.figure import Figure
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QDialog, QHBoxLayout, QVBoxLayout, QWidget

from .buttons import IconButton, SegmentedChoice
from .datasets import INTENSITY_COL, PPM_COL, SendOptions, build_datasets, has_other_data
from .plot_types import INTEGRAL, PEAKS, draw_integral, draw_peaks
from .sidebar import Text

_FONTS = ["Yu Gothic UI", "Yu Gothic", "Meiryo", "Hiragino Sans", "DejaVu Sans"]
_DRAWERS = {INTEGRAL: draw_integral, PEAKS: draw_peaks}


def draw_preview(ax, datasets):
    """本体が描くのと同じ関数で描く。"""
    for ds in datasets:
        x, y = ds.df[ds.x_col_name].to_numpy(), ds.df[ds.y_col_name].to_numpy()
        drawer = _DRAWERS.get(ds.plot_type)
        if drawer:
            drawer(ds, ax, x, y)
        else:
            ax.plot(x, y, color=ds.color, linewidth=ds.linewidth)
    x = datasets[0].df[PPM_COL]
    ax.set_xlim(x.max(), x.min())
    ax.set_xlabel(PPM_COL, fontfamily=_FONTS)
    ax.set_ylabel(INTENSITY_COL, fontfamily=_FONTS)


class SendDialog(QDialog):
    def __init__(self, measurement, view, options, color, parent=None, existing=None):
        """existing はグラフにもうあるデータセット。None なら、X 軸の向きを変えられない本体(プラグイン API 2.3)。"""
        super().__init__(parent)
        self.setWindowTitle("グラフに送る")
        self._measurement, self._view, self._color = measurement, view, color
        self.datasets = build_datasets(measurement, view, options, color)
        self._mixed = has_other_data(existing or [], self.datasets[0].subplot_target)
        left = QVBoxLayout()
        left.setSpacing(9)
        state = measurement.state
        left.addWidget(Text("送るもの", "text_primary", 14, True))
        left.addWidget(Text("スペクトルに加えて送るものを選びます。"))
        self.integrals = self._switch(left, "積分", options.integrals, bool(state["integrals"]), "範囲がありません")
        self.integral_box = QWidget()
        inner = QVBoxLayout(self.integral_box)
        inner.setContentsMargins(40, 0, 0, 4)
        self.style_choice = SegmentedChoice(["曲線を上に", "線を下に"], stretch=True)
        self.style_choice.set_index(int(options.integral_style == "line"))
        inner.addWidget(self.style_choice)
        self.values = self._switch(inner, "値を付ける", options.values)
        left.addWidget(self.integral_box)
        self.peaks = self._switch(left, "ピークのラベル", options.peaks, bool(state["peaks"]), "ピークがありません")
        left.addSpacing(8)
        left.addWidget(Text("範囲", size=12, bold=True))
        self.range_choice = SegmentedChoice(["見えている範囲", "全範囲"], stretch=True)
        self.range_choice.set_index(int(options.whole_range))
        left.addWidget(self.range_choice)
        left.addSpacing(8)
        left.addWidget(Text("強度", size=12, bold=True))
        self.height_choice = SegmentedChoice(["そのまま", "最大を 100 に"], stretch=True)
        self.height_choice.set_index(int(options.normalize))
        left.addWidget(self.height_choice)
        self.direction = None
        if existing is not None:
            left.addSpacing(8)
            left.addWidget(Text("X 軸の向き", size=12, bold=True))
            self.direction = self._switch(left, "右ほど小さくする", options.invert_x and not self._mixed)
            if self._mixed:
                left.addWidget(Text("このグラフには NMR 以外のデータがあります。オンにすると、その向きも変わります"
                                    "(ここだけは次に引き継ぎません)。"))
            self.direction.toggled.connect(self._show_axis_note)
        left.addWidget(Text("選んだ内容は次に送るときも使います。"))
        left.addStretch(1)
        buttons = QHBoxLayout()
        buttons.addWidget(IconButton("キャンセル", "x", self.reject), 1)
        self.send_button = IconButton("送る", "chart-line", self.accept, role="primary")
        self.send_button.setDefault(True)
        buttons.addWidget(self.send_button, 1)
        left.addLayout(buttons)
        for choice in (self.style_choice, self.range_choice, self.height_choice):
            choice.chosen.connect(self.refresh)
        for switch in (self.integrals, self.values, self.peaks):
            switch.toggled.connect(self.refresh)

        right = QVBoxLayout()
        right.setSpacing(8)
        right.addWidget(Text("本体のグラフでの見え方", "text_primary", 14, True))
        self.figure = Figure(figsize=(6.4, 4.2), layout="constrained", facecolor="white")
        self.canvas = FigureCanvasQTAgg(self.figure)
        self.canvas.setMinimumSize(420, 300)
        right.addWidget(self.canvas, 1)
        right.addWidget(Text("追加されるデータセット", size=12, bold=True))
        self.listing = Text("", "text_primary")
        right.addWidget(self.listing)
        self.axis_note = Text()
        right.addWidget(self.axis_note)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 16)
        layout.setSpacing(20)
        holder = QWidget()
        holder.setFixedWidth(270)
        holder.setLayout(left)
        left.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(holder)
        layout.addLayout(right, 1)
        self.resize(980, 600)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        self._show_axis_note()      # 画面に入れてから。先に見せると別のウィンドウになる
        self.refresh()

    @staticmethod
    def _switch(layout, text, on, available=True, why=""):
        box = ui.make_switch(QCheckBox(text if available else f"{text}({why})"))
        box.setChecked(on and available)
        box.setEnabled(available)
        layout.addWidget(box)
        return box

    def options(self, before=None):
        """今の選び方。範囲やピークが無くて選べなかったものは、前の選び方(before)のままにする。"""
        chosen = SendOptions(
            integrals=self.integrals.isChecked(), values=self.values.isChecked(), peaks=self.peaks.isChecked(),
            integral_style="line" if self.style_choice.index else "curve",
            whole_range=bool(self.range_choice.index), normalize=bool(self.height_choice.index),
            invert_x=self.direction is None or self.direction.isChecked())
        if before is not None:
            if self.direction is None or self._mixed:       # ほかのデータがあるときの選び方は、次に引き継がない
                chosen.invert_x = before.invert_x
            if not self.integrals.isEnabled():
                chosen.integrals = before.integrals
            if not self.peaks.isEnabled():
                chosen.peaks = before.peaks
        return chosen

    def turns_axis(self):
        return self.direction is not None and self.direction.isChecked()

    def _show_axis_note(self, *_):
        if self.direction is None:
            self.axis_note.setText("送ったあとに、本体の X 軸の設定で「軸を反転」をオンにしてください"
                                   "(上の図は反転した状態です)。")
        else:
            self.axis_note.setText("X 軸の向きは変えません。上の図と同じ向きにするときは、本体の X 軸の設定の"
                                   "「軸を反転」で切り替えます。")
        self.axis_note.setVisible(not self.turns_axis())

    def refresh(self, *_):
        self.integral_box.setEnabled(self.integrals.isChecked())
        self.datasets = build_datasets(self._measurement, self._view, self.options(), self._color)
        self.figure.clear()
        draw_preview(self.figure.add_subplot(), self.datasets)
        self.canvas.draw_idle()
        self.listing.setText("\n".join(f"・{ds.name}" for ds in self.datasets))

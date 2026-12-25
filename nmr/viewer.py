"""NMR ビューアのウィンドウと、「プラグイン」ページに出すパネル。

本体の窓口 ctx はタブごとのパネルに渡されるので、パネルが ctx と Editor を持ち、ビューアは別のウィンドウで開く。
"""
import os
import weakref

from graphica.plugin import ui
from PySide6.QtCore import QEvent, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QPushButton,
    QStyle, QStyledItemDelegate, QVBoxLayout, QWidget,
)

from .bruker import BrukerError, explain_missing, find_spectra
from .buttons import IconButton, SegmentedChoice, load_icon, mix
from .canvas import OverviewBar, SpectrumCanvas
from .datasets import SendOptions
from .editor import MODES, Editor
from .references import nucleus_label, solvent_label
from .settings import load_settings, save_settings
from .sidebar import SideBar, Text
from .taskbar import show_in_taskbar

MODE_BUTTONS = [("表示", "eye"), ("位相", "rotate"), ("ベースライン", "wave-sine"), ("校正", "ruler-2"),
                ("積分", "math-integral"), ("ピーク", "chart-dots")]
HINTS = {
    "view": "<b>ドラッグ</b> 拡大 / <b>ダブルクリック</b> 全体 / <b>ホイール</b> 縦の倍率 / "
            "<b>Ctrl+ホイール</b> 横の拡大 / <b>Shift+ホイール</b> 横に動かす",
    "phase": "右の <b>0</b> と <b>1</b> を押したまま上下に動かす(Shift で細かく) / <b>クリック</b> 基準のピーク / "
             "<b>ドラッグ</b> 拡大",
    "base": "「点」: <b>クリック</b> 点を置く、点を<b>ドラッグ</b>して動かす、<b>右クリック</b>で消す / "
            "「係数」: A〜E を上下に動かす",
    "cal": "合わせるピークを<b>クリック</b>して、右の欄で値を選ぶ / <b>ドラッグ</b> 拡大",
    "int": "<b>ドラッグ</b> 範囲を作る / <b>端をドラッグ</b> 範囲を直す / <b>右クリック</b> 分ける・基準にする・消す / "
           "<b>軸の上をドラッグ</b> 拡大",
    "peak": "<b>ドラッグで囲む</b> 下の辺より高いピークを検出 / <b>クリック</b> 1つ追加・選択 / "
            "<b>Shift+ドラッグ</b> 範囲内を消す / <b>軸の上をドラッグ</b> 拡大",
}
WELCOME = ("「測定を開く」で、TopSpin の測定名のフォルダか、その中の実験番号のフォルダを選びます。\n"
           "エクスプローラーからここへドラッグ&ドロップしても開けます。")

# 保存した後に測定が変わっていたときの知らせ(reopen.py)のボタン。(文字, アイコン, 答え)
ANSWERS = {
    "positions": [("同じ ppm に合わせる", "ruler-2", "keep"), ("TopSpin の積分とピーク", "restore", "topspin")],
    "calibration": [("保存したときの校正", "ruler-2", "keep"), ("TopSpin の校正", "restore", "topspin")],
    "corrections": [("閉じる", "x", "keep")],
    "unknown": [("このまま使う", "ruler-2", "keep"), ("TopSpin の積分とピーク", "restore", "topspin")],
}

# 開いているパネル。メニューの項目から同じタブのビューアを探すのに使う(ctx はタブごとに1つ)
_PANELS = weakref.WeakSet()


def panel_for(ctx):
    return next((p for p in list(_PANELS) if p.ctx is ctx), None)


class RunDelegate(QStyledItemDelegate):
    """一覧の1行: 上に測定名(2行まで)、下に実験番号・核種・溶媒。"""

    @staticmethod
    def _name_shape(name, font, width):
        """(折り返し方, 高さ)。空白で折り返し、空白の無い長い名前は途中で折る。"""
        metrics = QFontMetrics(font)
        flags = Qt.TextFlag.TextWordWrap
        box = metrics.boundingRect(QRect(0, 0, width, 1000), flags, name)
        if box.width() > width:
            flags = Qt.TextFlag.TextWrapAnywhere
            box = metrics.boundingRect(QRect(0, 0, width, 1000), flags, name)
        return flags, metrics.lineSpacing() * (2 if box.height() > metrics.lineSpacing() * 1.5 else 1)

    @staticmethod
    def _bold(option):
        font = QFont(option.font)
        font.setBold(True)
        return font

    def sizeHint(self, option, index):
        width = self.parent().viewport().width() - 26
        name = index.data(Qt.ItemDataRole.UserRole).name
        height = self._name_shape(name, self._bold(option), width)[1]
        return QSize(100, height + option.fontMetrics.lineSpacing() + 15)

    def paint(self, painter, option, index):
        run = index.data(Qt.ItemDataRole.UserRole)
        rect = option.rect.adjusted(4, 1, -4, -1)
        painter.save()
        painter.setRenderHint(painter.RenderHint.Antialiasing)
        state = option.state
        if state & QStyle.StateFlag.State_Selected or state & QStyle.StateFlag.State_MouseOver:
            amount = ("accent", 0.16) if state & QStyle.StateFlag.State_Selected else ("text_secondary", 0.08)
            painter.setBrush(QColor(mix(amount[0], "surface", amount[1])))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawRoundedRect(rect, 6, 6)
        missing = run.measurement is None
        inner = rect.adjusted(9, 5, -9, -5)
        painter.setFont(self._bold(option))
        painter.setPen(QColor(ui.theme_color("text_muted" if missing else "text_primary")))
        flags, height = self._name_shape(run.name, painter.font(), inner.width())
        painter.drawText(QRect(inner.x(), inner.y(), inner.width(), height), flags, run.name)
        painter.setFont(option.font)
        painter.setPen(QColor(ui.theme_color("text_secondary")))
        painter.drawText(QRect(inner.x(), inner.y() + height, inner.width(), inner.height() - height),
                         Qt.AlignmentFlag.AlignBottom, painter.fontMetrics().elidedText(
                             run_detail(run), Qt.TextElideMode.ElideRight, inner.width()))
        painter.restore()


def run_detail(run):
    if run.measurement is None:
        return "フォルダが見つかりません"
    raw = run.measurement.raw
    return "・".join(t for t in ("要確認" if run.notices else "", raw.expno, nucleus_label(raw.nucleus),
                                solvent_label(raw.solvent)) if t)


class NoticeBar(QWidget):
    """スペクトルの上に出す知らせ。答えるまで残る。"""

    def __init__(self, notice, editor):
        super().__init__()
        self.setObjectName("nmrNotice")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        line = QHBoxLayout(self)
        line.setContentsMargins(14, 7, 10, 7)
        line.setSpacing(8)
        line.addWidget(Text(notice["text"], "text_primary"), 1)
        self.buttons = {}
        for text, icon, choice in ANSWERS[notice["kind"]]:
            self.buttons[choice] = IconButton(text, icon, lambda c=choice: editor.answer(notice["kind"], c), "soft")
            line.addWidget(self.buttons[choice])


class ViewerWindow(QWidget):
    """閉じても中身は残る(隠すだけ)。"""

    def __init__(self, panel):
        super().__init__(panel, Qt.WindowType.Window)
        self.setAttribute(Qt.WidgetAttribute.WA_QuitOnClose, False)     # 本体を閉じたらアプリが終わるように
        self.setWindowTitle("NMR ビューア - Graphica")
        self.setAcceptDrops(True)
        self.panel, self.editor = panel, panel.editor
        self._placed, self._shown_notices = False, []
        self._build()
        self._shortcuts()
        self.editor.changed.connect(self.refresh)
        self.editor.runs_changed.connect(self._show_runs)
        self.editor.notice.connect(self.toast)
        self._show_runs()
        self.refresh()

    def _build(self):
        editor, panel = self.editor, self.panel
        self.bar = QWidget()
        self.bar.setObjectName("nmrBar")
        self.bar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        bar = QHBoxLayout(self.bar)
        bar.setContentsMargins(10, 7, 10, 7)
        bar.setSpacing(10)
        bar.addWidget(IconButton("測定を開く", "folder-open", panel.choose_folder, "soft", "Ctrl+O"))
        self.modes = SegmentedChoice([t for t, _i in MODE_BUTTONS], [i for _t, i in MODE_BUTTONS])
        self.modes.chosen.connect(lambda k: editor.set_mode(MODES[k]))
        bar.addWidget(self.modes)
        self.undo_button = IconButton("元に戻す", "arrow-back-up", editor.undo, "soft", "元に戻す (Ctrl+Z)")
        self.redo_button = IconButton("", "arrow-forward-up", editor.redo, "soft", "やり直す (Ctrl+Y)")
        self.redo_button.setAccessibleName("やり直す")
        bar.addWidget(self.undo_button)
        bar.addWidget(self.redo_button)
        bar.addStretch(1)
        self.send_button = IconButton("グラフに送る", "chart-line", panel.send, "primary")
        bar.addWidget(self.send_button)

        self.list = QListWidget()
        self.list.setFixedWidth(212)
        self.list.setVerticalScrollMode(QListWidget.ScrollMode.ScrollPerPixel)
        self.list.setFrameShape(QListWidget.Shape.NoFrame)
        self.list.setItemDelegate(RunDelegate(self.list))
        self.list.setMouseTracking(True)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.currentRowChanged.connect(self._row_changed)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._run_menu)
        self.left = QWidget()
        left = QVBoxLayout(self.left)
        left.setContentsMargins(4, 10, 4, 4)
        left.setSpacing(6)
        title = Text("測定", size=12, bold=True)
        title.setContentsMargins(9, 0, 0, 0)
        left.addWidget(title)
        left.addWidget(self.list, 1)

        self.name = Text("", "text_primary", 14, True)
        self.detail, self.readout = Text(), Text()
        for label in (self.name, self.detail, self.readout):
            label.setWordWrap(False)
        heading = QHBoxLayout()
        heading.setContentsMargins(14, 8, 14, 4)
        heading.setSpacing(12)
        heading.addWidget(self.name)
        heading.addWidget(self.detail)
        heading.addStretch(1)
        heading.addWidget(self.readout)
        self.canvas, self.overview = SpectrumCanvas(editor), OverviewBar(editor)
        self.canvas.hovered.connect(self.readout.setText)
        self.hint = Text()
        self.hint.setContentsMargins(14, 6, 14, 7)
        self.center = QWidget()
        center = QVBoxLayout(self.center)
        center.setContentsMargins(0, 0, 0, 0)
        center.setSpacing(0)
        center.addLayout(heading)
        self.notices = QVBoxLayout()
        self.notices.setSpacing(1)
        center.addLayout(self.notices)
        center.addWidget(self.canvas, 1)
        center.addWidget(self._line())
        center.addWidget(self.overview)
        center.addWidget(self._line())
        center.addWidget(self.hint)

        self.welcome = QWidget()
        welcome = QVBoxLayout(self.welcome)
        welcome.addStretch(1)
        self.welcome_text = Text(WELCOME)
        self.welcome_text.setAlignment(Qt.AlignmentFlag.AlignCenter)
        welcome.addWidget(self.welcome_text)
        self.welcome_button = IconButton("測定を開く", "folder-open", self._welcome_clicked)
        welcome.addSpacing(8)
        welcome.addWidget(self.welcome_button, 0, Qt.AlignmentFlag.AlignHCenter)
        welcome.addStretch(1)

        self.side = SideBar(editor)
        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.left)
        body.addWidget(self._line(vertical=True))
        body.addWidget(self.center, 1)
        body.addWidget(self.welcome, 1)
        body.addWidget(self._line(vertical=True))
        body.addWidget(self.side)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.bar)
        layout.addLayout(body, 1)
        self.setMinimumSize(980, 560)
        self._apply_colors()

    def _line(self, vertical=False):
        line = QWidget()
        line.setObjectName("nmrLine")
        line.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        line.setFixedWidth(1) if vertical else line.setFixedHeight(1)
        return line

    def _apply_colors(self):
        style = (f"ViewerWindow, #nmrPage {{ background: {ui.theme_color('surface')}; }}"
                 f"#nmrBar {{ background: {mix('text_secondary', 'surface', 0.13)}; }}"
                 f"#nmrNotice {{ background: {mix('accent', 'surface', 0.14)}; }}"
                 f"#nmrLine {{ background: {ui.theme_color('border')}; }}"
                 f"QListWidget {{ background: transparent; border: none; }}")
        if style != getattr(self, "_style", None):
            self._style = style         # setStyleSheet も changeEvent を呼ぶので、先に覚える
            self.setStyleSheet(style)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.StyleChange, QEvent.Type.PaletteChange) and hasattr(self, "side"):
            self._apply_colors()

    def _shortcuts(self):
        editor = self.editor
        for keys, action in (("Ctrl+O", self.panel.choose_folder), ("Ctrl+Z", editor.undo), ("Ctrl+Y", editor.redo),
                             ("Ctrl+Shift+Z", editor.redo), ("Delete", self._delete), ("Ctrl+A", self._select_all),
                             ("Escape", self.canvas.cancel_drag)):
            QShortcut(QKeySequence(keys), self, action)

    def _delete(self):
        if self.editor.mode == "peak" and self.editor.selection:
            self.editor.remove_peaks(self.editor.selection)

    def _select_all(self):
        if self.editor.mode == "peak" and self.editor.m is not None:
            self.editor.selection = set(self.editor.m.state["peaks"])
            self.editor.changed.emit()

    # ---------------------------------------------------------------- 表示
    def open(self):
        if not self._placed:
            self._placed = True
            show_in_taskbar(self)
            area = self.screen().availableGeometry()
            width, height = min(int(area.width() * 0.85), 1600), min(int(area.height() * 0.85), 1000)
            self.setGeometry(area.x() + (area.width() - width) // 2, area.y() + (area.height() - height) // 2,
                             width, height)
        if self.isMinimized():
            self.showNormal()
        self.show()
        self.canvas.setFocus()
        self.raise_()
        self.activateWindow()

    def toast(self, text):
        ui.show_toast(self, text)

    def _show_runs(self):
        editor = self.editor
        self.list.blockSignals(True)
        self.list.clear()
        for run in editor.runs:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, run)
            item.setToolTip(run.path)
            self.list.addItem(item)
        self.list.setCurrentRow(editor.current)
        self.list.blockSignals(False)

    def _row_changed(self, row):
        if row >= 0 and row != self.editor.current:
            self.editor.select(row)

    def _run_menu(self, pos):
        row = self.list.indexAt(pos).row()
        if row < 0:
            return
        ink, menu = ui.theme_color("text_secondary"), QMenu(self)
        if self.editor.runs[row].measurement is None:
            menu.addAction(load_icon("folder-open", ink), "フォルダを選ぶ", lambda: self.panel.relocate(row))
        menu.addAction(load_icon("x", ink), "一覧から外す", lambda: self.editor.remove(row))
        menu.exec(self.list.viewport().mapToGlobal(pos))
        menu.deleteLater()

    def refresh(self):
        editor, m = self.editor, self.editor.m
        self.modes.set_index(MODES.index(editor.mode))
        self.modes.setEnabled(m is not None)
        self.send_button.setEnabled(m is not None)
        self.undo_button.setEnabled(m is not None and m.can_undo())
        self.redo_button.setEnabled(m is not None and m.can_redo())
        self.center.setVisible(m is not None)
        self.welcome.setVisible(m is None)
        if m is None:
            missing = editor.run is not None
            self.welcome_text.setText(
                f"測定のフォルダが見つかりません。\n{editor.run.path}\n\n"
                "移動した先のフォルダを選んでください。補正の値は残っています。" if missing else WELCOME)
            self.welcome_button.set_face("フォルダを選ぶ" if missing else "測定を開く", "folder-open")
            return
        raw = m.raw
        self.name.setText(self.name.fontMetrics().elidedText(raw.name, Qt.TextElideMode.ElideMiddle, 420))
        self.name.setToolTip(raw.path)
        self.detail.setText(f"{nucleus_label(raw.nucleus)} NMR({raw.frequency:.0f} MHz, {solvent_label(raw.solvent)})")
        self.hint.setText(HINTS[editor.mode])
        self._show_notices(editor.run.notices)

    def _show_notices(self, notices):
        if notices == self._shown_notices:
            return
        self._shown_notices = list(notices)
        while self.notices.count():
            bar = self.notices.takeAt(0).widget()
            bar.hide()
            bar.deleteLater()
        for notice in notices:
            self.notices.addWidget(NoticeBar(notice, self.editor))

    def _welcome_clicked(self):
        if self.editor.run is not None:
            self.panel.relocate(self.editor.current)
        else:
            self.panel.choose_folder()

    # ---------------------------------------------------------------- ドラッグ&ドロップ
    @staticmethod
    def _dropped(event):
        return [u.toLocalFile() for u in event.mimeData().urls() if u.isLocalFile()]

    def dragEnterEvent(self, event):
        if self._dropped(event):
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [p if os.path.isdir(p) else os.path.dirname(p) for p in self._dropped(event)]
        event.acceptProposedAction()
        self.panel.open_folders(paths)


class NmrPanel(QWidget):
    def __init__(self, ctx, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.settings = load_settings(ctx.data_dir)
        self.editor = Editor(self)
        self.editor.load_preferences(self.settings)
        self.editor.preferences_changed.connect(lambda: self._remember(**self.editor.preferences()))
        self._waiting = False       # 開いたプロジェクトのデータを、まだ読んでいない
        self._build()
        self.window_ = ViewerWindow(self)
        self.editor.runs_changed.connect(self.refresh)
        ctx.on_project_saving(self.store)
        ctx.on_project_loaded(self._project_loaded)
        self._project_loaded()
        _PANELS.add(self)

    def _build(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 0, 12, 8)
        layout.setSpacing(0)
        box, form = ui.section("NMR ビューア")
        intro = QLabel("TopSpin の1次元スペクトルの補正・積分・ピーク検出は、別のウィンドウで行います。")
        intro.setWordWrap(True)
        form.addRow(intro)
        self.open_button = QPushButton("NMR ビューアを開く")
        self.open_button.clicked.connect(self.open_window)
        form.addRow(self.open_button)
        layout.addWidget(box)
        box, form = ui.section("測定")
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        form.addRow(self.summary)
        layout.addWidget(box)
        layout.addStretch(1)

    def refresh(self):
        if self._waiting:
            runs = (self.ctx.project_data() or {}).get("runs", [])
            names = [r.get("name", "") for r in runs]
        else:
            names = [f"{r.name}({run_detail(r)})" for r in self.editor.runs]
        more = f"\nほか {len(names) - 12} 件" if len(names) > 12 else ""
        self.summary.setText("\n".join(names[:12]) + more if names else "まだ開いていません。")

    # ---------------------------------------------------------------- 開く
    def open_window(self):
        self._load_waiting()
        self.window_.open()

    def choose_folder(self):
        folder = QFileDialog.getExistingDirectory(self.window_, "測定名か実験番号のフォルダを選ぶ",
                                                  self.settings.get("last_folder", ""))
        if folder:
            self._remember(last_folder=os.path.dirname(folder))
            self.open_folders([folder])

    def open_folders(self, folders):
        self._load_waiting()
        first, errors = None, []
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for folder in folders:
                found = find_spectra(folder)
                if not found:
                    errors.append(f"{folder}\n{explain_missing(folder)}")
                for path in found:
                    try:
                        index = self.editor.add(path)
                    except BrukerError as e:
                        errors.append(f"{path}\n{e}")
                        continue
                    first = index if first is None else first
        finally:
            QApplication.restoreOverrideCursor()
        if first is not None:
            self.editor.select(first)
        if errors:
            more = f"\n\nほか {len(errors) - 5} 件" if len(errors) > 5 else ""
            self.ctx.show_error("\n\n".join(errors[:5]) + more, "NMR の測定を開けません")

    def relocate(self, index):
        run = self.editor.runs[index]
        folder = QFileDialog.getExistingDirectory(self.window_, f"{run.name} の移動先のフォルダを選ぶ",
                                                  self.settings.get("last_folder", ""))
        if not folder:
            return
        path = matching_path(run.path, find_spectra(folder))
        if path is None or not self.editor.relocate(index, path):
            self.ctx.show_error(f"選んだフォルダに、{run.name} と同じ実験番号の測定がありません。", "NMR の測定を開けません")

    # ---------------------------------------------------------------- 送る
    def next_color(self):
        cycle = self.ctx.active_color_cycle() or ["#1f77b4"]
        return cycle[len(self.ctx.datasets()) % len(cycle)]

    def send(self):
        from .send_dialog import SendDialog
        if self.editor.m is None:
            return
        before = SendOptions.from_dict(self.settings.get("send"))
        existing = self.ctx.datasets() if hasattr(self.ctx, "set_x_axis_inverted") else None
        dialog = SendDialog(self.editor.m, self.editor.run.view, before, self.next_color(), self.window_, existing)
        try:
            if dialog.exec() != SendDialog.DialogCode.Accepted:
                return
            self._remember(send=dialog.options(before).to_dict())
            self.add_to_graph(dialog.datasets, dialog.turns_axis())
        finally:
            dialog.deleteLater()

    def add_to_graph(self, datasets, invert=False):
        """invert は、プラグイン API 2.4 以上の本体でだけ True にする。"""
        with self.ctx.undo_group("[NMR] スペクトルを追加"):
            for ds in datasets:
                self.ctx.add_dataset(ds)
            if invert:
                for subplot in sorted({ds.subplot_target for ds in datasets}):
                    self.ctx.set_x_axis_inverted(True, subplot=subplot)
        self.window_.toast("グラフに追加しました(本体の Ctrl+Z 1回で戻せます)")

    # ---------------------------------------------------------------- 保存
    def _remember(self, **changes):
        # ほかのタブで変えた設定を消さないよう、読み直してから変わった分だけ入れる
        self.settings = {**load_settings(self.ctx.data_dir), **changes}
        save_settings(self.ctx.data_dir, self.settings)

    def store(self):
        if not self._waiting:       # 読んでいない間は、プロジェクトの中のデータがそのまま最新
            self.ctx.set_project_data(self.editor.to_dict())

    def _project_loaded(self):
        # 測定を読むのはビューアを開いてから(開かないプロジェクトで、起動を遅くしない)
        self._waiting = True
        if self.window_.isVisible():
            self._load_waiting()
        self.refresh()

    def _load_waiting(self):
        if self._waiting:
            self._waiting = False
            self.editor.load_dict(self.ctx.project_data())

    def closeEvent(self, event):
        self.window_.close()
        super().closeEvent(event)


def matching_path(old, found):
    """選び直したフォルダの中から、前と同じ測定(実験番号・処理番号が同じもの)を選ぶ。"""
    def tail(path):
        parts = os.path.normcase(path).replace("\\", "/").split("/")
        return parts[-3:]           # 実験番号 / pdata / 処理番号
    same = [p for p in found if tail(p) == tail(old)]
    name = os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(old)))).lower()
    named = [p for p in same if os.path.basename(os.path.dirname(os.path.dirname(os.path.dirname(p)))).lower() == name]
    return next(iter(named or same), None)

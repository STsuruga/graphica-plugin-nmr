"""ビューアの操作の中心。開いている測定・モード・選択を持ち、変わったことを画面の部品に知らせる。

画面の部品(スペクトル・全体図・右の欄・一覧)は、互いを知らずにこれだけを見る。
"""
import os

from PySide6.QtCore import QObject, Signal

from .bruker import read_spectrum
from .measurement import no_baseline
from .reopen import axis_of, reopen

MODES = ("view", "phase", "base", "cal", "int", "peak")
PHASE_SPEEDS = (0.25, 0.5, 1.0, 2.0, 4.0)
MAX_ZOOM, MIN_ZOOM = 2000.0, 0.2
FORMAT = 1


class Run:
    """一覧の1行。測定フォルダが見つからない間は measurement が None で、保存されていた補正と軸だけを持つ。

    notices は、保存した後に測定が変わっていたときの知らせ(reopen.py)。答えるまで、保存しても残す。
    """

    def __init__(self, path, saved=None, axis=None, view=None, zoom=1.0, name="", notices=()):
        self.path, self.measurement, self.saved, self.axis = path, None, saved, axis
        self.notices = list(notices)
        self.view, self.zoom, self.percent = view, zoom, None
        self.name = name

    def to_dict(self):
        state = self.measurement.state if self.measurement else self.saved
        out = {"path": self.path, "name": self.name, "state": state,
               "view": list(self.view) if self.view else None, "zoom": self.zoom}
        if self.axis:
            out["axis"] = self.axis
        if self.notices:
            out["notices"] = self.notices
        return out

    def open(self, path):
        """測定を読んで、保存されていた補正を合わせる。読めなければ例外で、何も変えない。"""
        raw = read_spectrum(path)
        measurement, view, notices = reopen(raw, self.saved, self.axis, self.view, self.notices)
        self.path, self.measurement, self.saved, self.axis = path, measurement, None, axis_of(raw)
        self.view, self.notices = view or measurement.full_range(), notices
        self.name = self.name or raw.name


class Editor(QObject):
    changed = Signal()          # 内容・モード・測定が変わった
    moved = Signal()            # ドラッグの途中(縦の基準と履歴はそのまま)
    viewed = Signal()           # 表示範囲だけが変わった
    runs_changed = Signal()     # 一覧が変わった
    notice = Signal(str)
    preferences_changed = Signal()      # どのプロジェクトでも使う好みが変わった

    def __init__(self, parent=None):
        super().__init__(parent)
        self.runs, self.current = [], -1
        self.mode = "view"
        self.selection = set()          # 選んだピーク(点の番号)
        self.picked = None              # 校正で選んだピーク
        self.baseline_tool = "points"
        self.skip_solvent = True
        self.phase_speed = 1.0          # 位相の 0 / 1 の速さの倍率
        self.scale = 1.0                # 縦の基準。ドラッグの途中では変えない(動かすたびに高さが変わると見比べられない)

    # ---------------------------------------------------------------- 好み
    def preferences(self):
        return {"skip_solvent": self.skip_solvent, "phase_speed": self.phase_speed}

    def load_preferences(self, saved):
        self.skip_solvent = bool(saved.get("skip_solvent", True))
        speed = saved.get("phase_speed")
        self.phase_speed = speed if speed in PHASE_SPEEDS else 1.0

    def set_preference(self, name, value):
        setattr(self, name, value)
        self.preferences_changed.emit()

    # ---------------------------------------------------------------- 測定
    @property
    def run(self):
        return self.runs[self.current] if 0 <= self.current < len(self.runs) else None

    @property
    def m(self):
        """選んでいる測定。無いか、フォルダが見つからなければ None。"""
        return self.run.measurement if self.run else None

    def add(self, path):
        """測定を開いて一覧に足し、その番号を返す(もう開いていればその番号)。読めなければ BrukerError。"""
        same = next((k for k, r in enumerate(self.runs) if _same_path(r.path, path)), None)
        if same is not None and self.runs[same].measurement:
            return same
        run = Run(path) if same is None else self.runs[same]
        run.open(path)
        if same is None:
            self.runs.append(run)
            return len(self.runs) - 1
        return same

    def select(self, index):
        self.current = index if self.runs else -1
        self._clear_picks()
        self.runs_changed.emit()
        self._announce()

    def remove(self, index):
        del self.runs[index]
        self.select(min(self.current - (index < self.current), len(self.runs) - 1))

    def set_mode(self, mode):
        self.mode = mode
        self._clear_picks()
        self._announce()

    def _clear_picks(self):
        self.selection.clear()
        self.picked = None

    def _announce(self):
        if self.m is not None:
            y = self.m.y
            self.scale = max(float(y.max()), -0.5 * float(y.min())) or 1.0      # 上下が逆の間も収まるように
            self.selection &= set(self.m.state["peaks"])
        self.changed.emit()

    # ---------------------------------------------------------------- 変更
    def edit(self, action, *args):
        """1回の操作。元に戻す1回分になる。"""
        self.begin()
        try:
            action(*args)
        finally:
            self.finish()

    def begin(self):
        self.m.remember()

    def finish(self):
        self.m.forget_unchanged()
        self._announce()

    def cancel(self):
        """begin の後の変更をなかったことにする。"""
        self.m.undo()
        self.m.drop_redo()
        self._announce()

    def undo(self):
        if self.m is not None and self.m.can_undo():
            self.m.undo()
            self._announce()

    def redo(self):
        if self.m is not None and self.m.can_redo():
            self.m.redo()
            self._announce()

    def reset(self):
        self.m.reset()
        self._announce()

    def answer(self, kind, choice):
        """知らせへの答え。choice は "keep"(保存したときのまま)か "topspin"。"""
        run = self.run
        notice = next(n for n in run.notices if n["kind"] == kind)
        run.notices = [n for n in run.notices if n is not notice]
        if kind == "calibration":
            self.edit(self.m.set_shift, notice["shift"] if choice == "keep" else 0.0)
        elif choice == "topspin":
            self.edit(self.m.use_topspin_positions)
        else:
            self.changed.emit()
        self.runs_changed.emit()

    # ---------------------------------------------------------------- それぞれのモード
    def auto_phase(self):
        try:
            self.edit(self.m.auto_phase)
        except ValueError as e:
            self.notice.emit(str(e))

    def set_pivot(self, index):
        self.edit(self.m.set_pivot, index)

    def clear_baseline(self):
        self.edit(lambda: self.m.set_baseline(**no_baseline()))

    def apply_baseline(self, applied):
        b = self.m.state["baseline"]
        self.edit(lambda: self.m.set_baseline(b["kind"], b["terms"], b["points"], applied))

    def add_baseline_point(self, index):
        self.edit(self.m.add_baseline_point, index)

    def remove_baseline_point(self, k):
        points = [p for i, p in enumerate(self.m.state["baseline"]["points"]) if i != k]
        self.edit(lambda: self.m.set_baseline("points" if points else "none", points=points))

    def turn_term(self, k, amount):
        """手動の多項式の係数を動かす(begin と finish の間で呼ぶ)。"""
        b = self.m.state["baseline"]
        terms = list(b["terms"]) if b["kind"] == "terms" else [0.0] * 5
        terms[k] += amount
        self.m.set_baseline("terms", terms=terms)

    def auto_calibrate(self):
        m, ref = self.m, self.m.solvent
        index = m.find_solvent()
        if index is None:
            self.notice.emit("溶媒のピークが見つかりませんでした。ピークをクリックして合わせてください。")
            return
        self.picked = index
        self.edit(m.calibrate, index, ref.ppm)
        self.notice.emit(f"溶媒のピークを {ref.ppm:.2f} ppm に合わせました")

    def calibrate(self, ppm):
        if self.picked is not None:
            self.edit(self.m.calibrate, self.picked, ppm)

    def clear_calibration(self):
        self.edit(self.m.set_shift, 0.0)

    @property
    def percent(self):
        return self.run.percent or self.m.default_percent

    def auto_integrals(self):
        self.edit(self.m.auto_integrals, self.percent, self.skip_solvent)
        if not self.m.state["integrals"]:
            self.notice.emit("しきい値より高いピークがありません")

    def clear_integrals(self):
        self.edit(lambda: self.m.remove_integrals(range(len(self.m.state["integrals"]))))

    def auto_peaks(self):
        self.edit(self.m.auto_peaks, self.percent, self.skip_solvent)
        if not self.m.state["peaks"]:
            self.notice.emit("しきい値より高いピークがありません")

    def pick_box(self, a, b, level):
        found = []
        self.edit(lambda: found.append(self.m.pick_box(a, b, level)))
        if not found[0]:
            self.notice.emit("囲んだ範囲に、下の辺より高いピークがありません")

    def remove_peaks(self, peaks):
        self.edit(self.m.remove_peaks, list(peaks))

    def visible_peaks(self):
        return self.m.peaks_between(self.m.index(self.run.view[0]), self.m.index(self.run.view[1]))

    # ---------------------------------------------------------------- 表示範囲
    def set_view(self, left, right):
        high, low = self.m.full_range()
        width = min(high - low, max(left - right, 20 * self.m.step))
        left = min(high, left)
        if left - width < low:
            left = low + width
        self.run.view = (left, left - width)
        self.viewed.emit()

    def set_zoom(self, zoom):
        self.run.zoom = min(MAX_ZOOM, max(MIN_ZOOM, zoom))
        self.viewed.emit()

    def show_all(self):
        self.run.zoom = 1.0
        self.set_view(*self.m.full_range())

    # ---------------------------------------------------------------- 保存
    def to_dict(self):
        if not self.runs:
            return None         # 何か入れると、空のタブを閉じるときにも保存の確認が出る
        return {"format": FORMAT, "current": self.current, "runs": [r.to_dict() for r in self.runs]}

    def load_dict(self, data):
        """保存した内容に入れ替える。フォルダが見つからない測定も、補正を失わないように一覧に残す。"""
        data = data or {}
        self.runs = []
        for entry in data.get("runs", []):
            view = entry.get("view")
            run = Run(entry["path"], saved=entry.get("state"), axis=entry.get("axis"),
                      view=tuple(view) if view else None, zoom=float(entry.get("zoom") or 1.0),
                      name=entry.get("name") or os.path.basename(entry["path"]), notices=entry.get("notices", ()))
            self.runs.append(run)
            self._try_open(run, run.path)
        self.mode = "view"
        self.select(min(max(int(data.get("current", 0)), 0), len(self.runs) - 1))

    def _try_open(self, run, path):
        try:
            run.open(path)
        except (ValueError, OSError, TypeError, KeyError):
            return False
        return True

    def relocate(self, index, path):
        """移動した測定フォルダを選び直す。同じ移動をしたほかの測定も、見つかれば開く。直した数を返す。"""
        old, count = self.runs[index].path, 0
        if not self._try_open(self.runs[index], path):
            return 0
        before, after = _moved_prefix(old, path)
        for run in self.runs:
            if run.measurement is None and _key(run.path).startswith(_key(before)):
                count += self._try_open(run, after + run.path[len(before):])
        self.select(index)
        return count + 1


def _key(path):
    return os.path.normcase(os.path.normpath(path))


def _same_path(a, b):
    return _key(a) == _key(b)


def _moved_prefix(old, new):
    """2つのパスの、後ろから見て同じ所を除いた前の部分。"""
    while os.path.basename(old) and os.path.basename(old).lower() == os.path.basename(new).lower():
        old, new = os.path.dirname(old), os.path.dirname(new)
    return old, new

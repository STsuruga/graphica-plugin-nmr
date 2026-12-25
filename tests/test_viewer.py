"""画面をマウスとキーで動かす。"""
import json
import shutil

import pytest
from conftest import requires_graphica

pytestmark = requires_graphica
pytest.importorskip("graphica.plugin.testing")

import synthetic as syn  # noqa: E402
from graphica.plugin.testing import FakePluginContext  # noqa: E402
from nmr.viewer import NmrPanel, matching_path  # noqa: E402
from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent, QMouseEvent, QWheelEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QFileDialog  # noqa: E402

RANGES = [(7.90, 7.78), (3.98, 3.78)]
LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
SHIFT, CTRL = Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.ControlModifier


@pytest.fixture
def ctx(tmp_path):
    (tmp_path / "settings").mkdir()
    return FakePluginContext(data_dir=str(tmp_path / "settings"))


@pytest.fixture
def folder(tmp_path):
    return syn.write(tmp_path / "data", intrng=RANGES, values=[2.0, 3.0], peaks=[7.85, 3.88])


def make_panel(ctx):
    panel = NmrPanel(ctx)
    panel.open_window()
    panel.window_.resize(1300, 760)
    QApplication.processEvents()
    return panel


@pytest.fixture
def panel(ctx, folder):
    panel = make_panel(ctx)
    panel.open_folders([str(folder)])
    QApplication.processEvents()
    yield panel
    panel.close()
    panel.deleteLater()


def mouse(widget, kind, x, y, button=LEFT, modifiers=NONE):
    held = LEFT if kind != QEvent.Type.MouseButtonRelease else Qt.MouseButton.NoButton
    at = QPointF(x, y)
    QApplication.sendEvent(widget, QMouseEvent(kind, at, widget.mapToGlobal(at), button, held, modifiers))


def drag(widget, start, end, modifiers=NONE):
    mouse(widget, QEvent.Type.MouseButtonPress, *start, modifiers=modifiers)
    middle = [(a + b) / 2 for a, b in zip(start, end)]
    for point in (middle, end):
        mouse(widget, QEvent.Type.MouseMove, *point, modifiers=modifiers)
    mouse(widget, QEvent.Type.MouseButtonRelease, *end, modifiers=modifiers)


def click(widget, x, y, modifiers=NONE):
    drag(widget, (x, y), (x, y), modifiers)


def mode(panel, name):
    panel.editor.set_mode(name)
    QApplication.processEvents()
    return panel.editor, panel.window_.canvas, panel.window_.side.pages[name]


def test_opens_and_takes_over(panel, ctx):
    e = panel.editor
    assert len(e.runs) == 1 and len(e.m.state["integrals"]) == 2 and len(e.m.state["peaks"]) == 2
    assert not ctx.messages and "sample" in panel.summary.text()
    panel.open_folders([e.run.path])
    assert len(e.runs) == 1         # 同じ測定は2つ開かない


def test_bad_folder_is_explained(panel, ctx, tmp_path):
    panel.open_folders([str(tmp_path / "settings")])
    assert ctx.messages[-1][0] == "error" and "見つかりません" in ctx.messages[-1][2]


def test_every_page_paints(panel):
    for name in ("view", "phase", "base", "cal", "int", "peak"):
        mode(panel, name)
        assert not panel.window_.grab().isNull()


def test_zoom_wheel_and_whole(panel):
    e, canvas, _page = mode(panel, "view")
    a, b = canvas.x_of(8.0), canvas.x_of(3.0)
    drag(canvas, (a, 100), (b, 150))
    assert e.run.view == pytest.approx((8.0, 3.0), abs=0.05)

    def wheel(modifiers):
        at = QPointF(canvas.width() / 2, 100)
        QApplication.sendEvent(canvas, QWheelEvent(at, canvas.mapToGlobal(at), QPoint(), QPoint(0, 120),
                                                   Qt.MouseButton.NoButton, modifiers, Qt.ScrollPhase.NoScrollPhase, False))
    wheel(NONE)
    assert e.run.zoom > 1.1
    wheel(CTRL)
    assert e.run.view[0] - e.run.view[1] < 4.5
    left = e.run.view[0]
    wheel(SHIFT)
    assert e.run.view[0] > left
    mouse(canvas, QEvent.Type.MouseButtonDblClick, 100, 100)
    assert e.run.view == e.m.full_range() and e.run.zoom == 1
    assert not e.m.can_undo()       # 見え方は「元に戻す」の対象にしない


def test_phase_knob_is_one_undo(panel):
    e, _canvas, page = mode(panel, "phase")
    knob = page.knobs[0]
    drag(knob, (20, 50), (20, 0))
    assert e.m.state["p0"] == pytest.approx(20)
    drag(knob, (20, 50), (20, 0), SHIFT)
    assert e.m.state["p0"] == pytest.approx(22)
    e.undo()
    e.undo()
    assert e.m.state["p0"] == 0 and not e.m.can_undo()
    page.boxes[1].setValue(15)
    assert e.m.state["p1"] == 15
    e.auto_phase()
    peak = e.m.index(3.88)
    assert abs(e.m.state["p0"] + e.m.state["p1"] * (peak - e.m.state["pivot"]) / e.m.size) < 2


def test_phase_speed_is_remembered(panel, ctx):
    e, _canvas, page = mode(panel, "phase")
    page.speed.buttons[3].click()
    drag(page.knobs[0], (20, 50), (20, 0))
    assert e.m.state["p0"] == pytest.approx(40)
    drag(page.knobs[1], (20, 0), (20, 50), SHIFT)
    assert e.m.state["p1"] == pytest.approx(-8)
    other = NmrPanel(ctx)
    assert other.editor.phase_speed == 2
    other._remember(last_folder="x")
    panel._remember(send={})
    assert json.loads((ctx_path(ctx) / "settings.json").read_text(encoding="utf-8"))["last_folder"] == "x"
    other.editor.load_preferences({"phase_speed": "fast"})
    assert other.editor.phase_speed == 1
    other.deleteLater()


def test_click_moves_the_pivot(panel):
    e, canvas, _page = mode(panel, "phase")
    e.edit(e.m.set_phase, 5, 40)
    before = e.m.y
    click(canvas, canvas.x_of(7.26), 200)
    assert float(e.m.ppm(e.m.state["pivot"])) == pytest.approx(7.26, abs=0.02)
    assert e.m.y == pytest.approx(before, abs=1e-3)


def test_baseline_points(panel):
    e, canvas, page = mode(panel, "base")
    click(canvas, canvas.x_of(11), 300)
    click(canvas, canvas.x_of(1), 300)
    points = e.m.state["baseline"]["points"]
    assert len(points) == 2 and page.apply.isEnabled()
    x, y = canvas.x_of(11), canvas.y_of(points[0][1])
    drag(canvas, (x, y), (x, y - 40))
    assert e.m.state["baseline"]["points"][0][1] == pytest.approx(canvas.value_at(y - 40), rel=0.05)
    page.apply.click()
    assert e.m.state["baseline"]["applied"] and e.m.y[2000] < 0
    page.adjust.click()
    assert not e.m.state["baseline"]["applied"] and (e.m.y == e.m.phased).all()
    texts = [t for t, _i, _f in canvas.menu_items(canvas.x_of(1), canvas.y_of(e.m.state["baseline"]["points"][1][1]))]
    assert "この点を消す" in texts
    e.remove_baseline_point(1)
    e.remove_baseline_point(0)
    assert e.m.state["baseline"]["kind"] == "none"


def test_baseline_terms(panel):
    e, canvas, page = mode(panel, "base")
    page.tool.buttons[1].click()
    click(canvas, canvas.x_of(11), 300)             # 係数を選んでいる間は点を置かない
    assert e.m.state["baseline"]["kind"] == "none"
    drag(page.knobs[1], (10, 40), (10, 0))
    b = e.m.state["baseline"]
    assert b["kind"] == "terms" and b["terms"][1] > 0 and b["terms"][0] == 0 and not b["applied"]
    e.edit(e.m.auto_baseline)
    assert e.m.state["baseline"]["kind"] == "auto" and page.clear.isEnabled()
    page.clear.click()
    assert e.m.state["baseline"]["kind"] == "none"


def test_calibration(panel):
    e, canvas, page = mode(panel, "cal")
    assert not page.fit.isEnabled()
    click(canvas, canvas.x_of(3.88), 300)
    page.references.setCurrentIndex(1)
    page.references.activated.emit(1)
    assert page.value.value() == 7.26
    page.value.setValue(3.90)
    page.fit.click()
    assert e.m.state["shift"] == pytest.approx(0.02, abs=0.005)
    page.auto.click()
    assert float(e.m.ppm(e.picked)) == pytest.approx(7.26)
    page.clear.click()
    assert e.m.state["shift"] == 0


def test_integrals(panel):
    e, canvas, page = mode(panel, "int")
    drag(canvas, (canvas.x_of(7.05), 200), (canvas.x_of(6.80), 220))
    assert len(e.m.state["integrals"]) == 3 and page.table.rowCount() == 3
    edge = canvas.x_of_index(e.m.state["integrals"][1][0])
    drag(canvas, (edge, 200), (edge - 25, 200))
    assert canvas.x_of_index(e.m.state["integrals"][1][0]) == pytest.approx(edge - 25, abs=0.5)
    mouse(canvas, QEvent.Type.MouseButtonPress, edge - 25, 200)
    mouse(canvas, QEvent.Type.MouseMove, edge - 60, 200)
    canvas.cancel_drag()                            # Esc で動かす前に戻る
    assert canvas.x_of_index(e.m.state["integrals"][1][0]) == pytest.approx(edge - 25, abs=0.5)
    items = {t: f for t, _i, f in canvas.menu_items(canvas.x_of(6.95), 200)}
    items["基準にする"]()
    assert e.m.state["reference"][0] == 2
    page.value.setValue(2)
    assert e.m.integral_values()[2] == pytest.approx(2)
    items["ここで分ける"]()
    assert len(e.m.state["integrals"]) == 4
    items["この範囲を消す"]()
    assert len(e.m.state["integrals"]) == 3
    page.table.cellClicked.emit(0, 0)
    assert e.m.state["reference"][0] == page.table.key(0)
    page.clear.click()
    assert e.m.state["integrals"] == [] and page.value_row.isHidden()
    e.undo()
    assert len(e.m.state["integrals"]) == 3


def test_peaks(panel):
    e, canvas, page = mode(panel, "peak")
    e.set_view(8.5, 3.0)
    base = canvas.y_of(e.m.top * 0.05)
    drag(canvas, (canvas.x_of(7.1), 200), (canvas.x_of(6.8), base))
    assert len(e.m.state["peaks"]) == 4
    drag(canvas, (canvas.x_of(7.1), 200), (canvas.x_of(6.8), 300), SHIFT)
    assert len(e.m.state["peaks"]) == 2
    click(canvas, canvas.x_of(7.26), 300)
    assert len(e.m.state["peaks"]) == 3
    x = canvas.x_of(3.88)
    click(canvas, x, 300)
    assert len(e.selection) == 1 and len(page.table.selectionModel().selectedRows()) == 1
    click(canvas, canvas.x_of(7.26), 300, CTRL)
    assert len(e.selection) == 2 and page.delete.text() == "選択を消す(2)"
    panel.window_._delete()
    assert len(e.m.state["peaks"]) == 1 and not e.selection
    page.table.selectRow(0)
    assert e.selection == set(e.m.state["peaks"])
    e.auto_peaks()
    e.set_view(8.5, 6.5)
    {t: f for t, _i, f in canvas.menu_items(5, 5)}["見えている範囲のピークを消す"]()
    assert [round(float(e.m.ppm(p)), 2) for p in e.m.state["peaks"]] == [3.88, 1.56]
    panel.window_._select_all()
    page.delete.click()
    assert e.m.state["peaks"] == []


def test_axis_drag_zooms_in_editing_modes(panel):
    e, canvas, _page = mode(panel, "int")
    drag(canvas, (canvas.x_of(8), canvas.axis_y + 10), (canvas.x_of(6), canvas.axis_y + 10))
    assert e.run.view == pytest.approx((8, 6), abs=0.05) and not e.m.can_undo()


def test_overview_moves_the_view(panel):
    e = panel.editor
    e.set_view(8, 6)
    bar = panel.window_.overview
    mouse(bar, QEvent.Type.MouseButtonPress, bar.width() / 2, 10)
    assert e.run.view == pytest.approx((7, 5), abs=0.05)


def test_send_is_one_undo(panel, ctx, monkeypatch):
    from nmr import send_dialog

    def accept(dialog):
        dialog.style_choice.buttons[1].click()
        dialog.peaks.setChecked(False)
        return dialog.DialogCode.Accepted
    monkeypatch.setattr(send_dialog.SendDialog, "exec", accept)
    panel.send()
    assert [d.name for d in ctx.datasets()] == ["sample (10, ¹H)", "sample (10, ¹H) 積分"]
    assert len(ctx.undo_descriptions) == 1
    saved = json.loads((ctx_path(ctx) / "settings.json").read_text(encoding="utf-8"))["send"]
    assert saved["integral_style"] == "line" and saved["peaks"] is False


def ctx_path(ctx):
    from pathlib import Path
    return Path(ctx.data_dir)


def test_project_round_trip(panel, ctx, folder):
    e = panel.editor
    e.edit(e.m.set_phase, 10, 5)
    e.set_view(8, 3)
    data = ctx.save_project()
    json.dumps(data)
    panel.window_.close()
    ctx.load_project(None)
    assert ctx.save_project() is None or panel._waiting     # 前のプロジェクトの内容を書かない
    panel.open_window()
    assert e.runs == [] and ctx.save_project() is None
    ctx.load_project(data)                                  # 開いたまま別のプロジェクトを開く
    assert e.m.state["p0"] == 10 and e.run.view == (8, 3)
    assert not e.m.can_undo()


def test_closed_viewer_does_not_read_or_lose_data(ctx, folder, panel):
    data = ctx.save_project()
    other = FakePluginContext(data_dir=ctx.data_dir, project_data=data)
    lazy = NmrPanel(other)
    assert lazy.editor.runs == [] and "sample" in lazy.summary.text()
    assert other.save_project() == data
    lazy.deleteLater()


def test_moved_folders_are_found_together(panel, ctx, folder, tmp_path):
    syn.write(tmp_path / "data", name="second")
    panel.open_folders([str(tmp_path / "data" / "second")])
    e = panel.editor
    e.edit(e.m.set_phase, 7, 0)
    data = ctx.save_project()
    shutil.move(str(tmp_path / "data"), str(tmp_path / "moved"))
    ctx.load_project(data)
    assert [r.measurement for r in e.runs] == [None, None]
    assert ctx.save_project() == data                       # 見つからなくても補正は失わない
    assert not panel.window_.grab().isNull() and panel.window_.welcome.isVisible()
    assert panel.window_.welcome_button.text() == "フォルダを選ぶ"

    def choose(*_args):
        return str(tmp_path / "moved" / "second")
    QFileDialog.getExistingDirectory, before = choose, QFileDialog.getExistingDirectory
    try:
        panel.relocate(1)
    finally:
        QFileDialog.getExistingDirectory = before
    assert all(r.measurement for r in e.runs) and e.m.state["p0"] == 7


def test_reprocessed_measurement_asks_above_the_spectrum(panel, ctx, tmp_path):
    e, window = panel.editor, panel.window_
    e.edit(e.m.calibrate, e.m.index(3.88), 3.91)
    data = json.loads(json.dumps(ctx.save_project()))
    assert window.notices.count() == 0
    shutil.rmtree(tmp_path / "data")
    left, sf = syn.LEFT + 0.1, syn.SF / (1 + 1e-7)          # TopSpin で点数を2倍にし、+0.1 ppm 校正した
    syn.write(tmp_path / "data", syn.spectrum(size=65536, noise=0.002) * 1e6, left=left, sf=sf,
              width=syn.WIDTH * syn.SF / sf)
    ctx.load_project(data)
    QApplication.processEvents()
    bars = [window.notices.itemAt(k).widget() for k in range(window.notices.count())]
    assert len(bars) == 2 and all(b.isVisible() for b in bars) and "要確認" in panel.summary.text()
    assert not window.grab().isNull()
    peaks = [float(e.m.ppm(p)) for p in e.m.state["peaks"]]
    assert peaks == pytest.approx([7.88, 3.91], abs=0.001)
    next(b for b in bars if "topspin" in b.buttons and "校正" in b.buttons["topspin"].text()).buttons["topspin"].click()
    assert [float(e.m.ppm(p)) for p in e.m.state["peaks"]] == pytest.approx([7.95, 3.98], abs=0.001)
    assert window.notices.count() == 1
    window.notices.itemAt(0).widget().buttons["keep"].click()
    assert window.notices.count() == 0 and "要確認" not in panel.summary.text()
    assert not ctx.save_project()["runs"][0].get("notices")


def test_matching_path():
    old = r"C:\a\x\10\pdata\1"
    assert matching_path(old, [r"D:\b\y\10\pdata\1", r"D:\b\x\10\pdata\1"]) == r"D:\b\x\10\pdata\1"
    assert matching_path(old, [r"D:\b\x\11\pdata\1"]) is None


def test_drop_opens(ctx, folder):
    panel = make_panel(ctx)
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(folder / "10" / "acqus"))])
    panel.window_.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, LEFT, NONE))
    assert len(panel.editor.runs) == 1
    panel.editor.remove(0)
    assert panel.editor.m is None and panel.window_.welcome.isVisible()
    panel.close()
    panel.deleteLater()

"""保存した後に、TopSpin で処理し直した・校正し直した測定を開き直す。正解は合成データの式の値。"""
import copy
import json
import re
import shutil

import numpy as np
import pytest

pytest.importorskip("PySide6")

import synthetic as syn  # noqa: E402
from nmr.bruker import find_spectra  # noqa: E402
from nmr.editor import Editor  # noqa: E402

RANGES = [(7.90, 7.78), (7.00, 6.88), (3.98, 3.78)]        # 面積は 2 : 2 : 3
PEAKS = [7.85, 7.83, 6.95, 6.93, 3.88]
WIDTH_HZ = syn.WIDTH * syn.SF


class Folder:
    """同じ測定フォルダを、TopSpin で処理し直したように書き換える。"""

    def __init__(self, tmp_path):
        self.root = tmp_path

    def process(self, size=syn.SIZE, left=syn.LEFT, width=syn.WIDTH, sr=0.0, lines=syn.LINES, change=None, noise=0.002,
                **options):
        """sr は TopSpin での校正(ppm)。SF と OFFSET が変わり、1r と Hz での幅は変わらない。"""
        shutil.rmtree(self.root / "sample", ignore_errors=True)
        z = syn.spectrum(lines, size=size, left=left, width=width, noise=noise) * 1e6
        z = z if change is None else change(z)
        sf = syn.SF / (1 + sr * 1e-6)
        syn.write(self.root, z, left=(syn.SF * (1 + left * 1e-6) / sf - 1) * 1e6, width=width * syn.SF / sf, sf=sf,
                  **options)
        return find_spectra(str(self.root / "sample"))[0]


@pytest.fixture
def folder(tmp_path):
    return Folder(tmp_path)


def opened(path):
    editor = Editor()
    editor.select(editor.add(path))
    m = editor.m
    for a, b in RANGES:
        m.add_integral(m.index(a), m.index(b))
    m.set_reference(2, 3)
    m.auto_peaks(2.0)
    m.remove_peaks([p for p in m.state["peaks"] if m.ppm(p) < 2])
    return editor


def saved(editor):
    return json.loads(json.dumps(editor.to_dict()))


def reopen(data):
    editor = Editor()
    editor.load_dict(copy.deepcopy(data))
    return editor


def without_axis(data):
    """v0.1.0 で保存した形。"""
    data = copy.deepcopy(data)
    for run in data["runs"]:
        assert set(run) - {"axis", "notices"} == {"path", "name", "state", "view", "zoom"}
        run.pop("axis", None)
        run.pop("notices", None)
    return data


def peaks(m):
    return sorted((float(m.ppm(p)) for p in m.state["peaks"]), reverse=True)


def ranges(m):
    return [tuple(float(v) for v in m.ppm(r)) for r in m.state["integrals"]]


def kinds(editor):
    return [n["kind"] for n in editor.run.notices]


# ---------------------------------------------------------------- 処理し直し
@pytest.mark.parametrize("new", [
    {"size": 65536}, {"size": 16384}, {"left": 10.0, "width": 10.0}, {"left": 20.0, "width": 24.0},
    {"size": 65536, "left": 12.0, "width": 12.5}, {"left": 14.5}, {"size": 65536, "sr": 0.1}])
def test_positions_stay_on_the_same_signals(folder, new):
    data = saved(opened(folder.process()))
    folder.process(**new)
    m = reopen(data).m
    moved = new.get("sr", 0.0)                          # TopSpin だけで校正したら、その値になる
    assert peaks(m) == pytest.approx([p + moved for p in PEAKS], abs=0.0015)
    assert np.array(ranges(m)) == pytest.approx(np.array(RANGES) + moved, abs=0.001)
    assert m.integral_values() == pytest.approx([2, 2, 3], abs=0.06)


def test_reprocessing_asks_which_positions_to_use(folder):
    data = saved(opened(folder.process()))
    folder.process(size=65536, intrng=[(3.95, 3.80)], values=[3.0], peaks=[3.88])
    editor = reopen(data)
    assert kinds(editor) == ["positions"] and "32768" in editor.run.notices[0]["text"]
    assert kinds(reopen(saved(editor))) == ["positions"]         # 答えるまでは、保存しても残る
    kept = json.dumps(editor.m.state)
    editor.answer("positions", "keep")
    assert json.dumps(editor.m.state) == kept and kinds(editor) == [] and not editor.m.can_undo()
    assert kinds(reopen(saved(editor))) == []

    editor = reopen(data)
    editor.answer("positions", "topspin")
    assert peaks(editor.m) == pytest.approx([3.88], abs=0.001) and len(editor.m.state["integrals"]) == 1
    editor.undo()
    assert len(editor.m.state["integrals"]) == 3 and kinds(editor) == []


def test_positions_outside_are_dropped_and_told(folder):
    data = saved(opened(folder.process()))
    folder.process(left=10.0, width=5.0)                # 3.88 ppm が範囲の外になる
    editor = reopen(data)
    m = editor.m
    assert peaks(m) == pytest.approx(PEAKS[:4], abs=0.0015) and len(m.state["integrals"]) == 2
    text = editor.run.notices[0]["text"]
    assert "積分 1 件" in text and "ピーク 1 件" in text and "基準" in text


def test_phase_and_baseline_stay_the_same_curve(folder):
    """支点・1次の位相・ベースラインの点と係数も、同じ ppm で同じ値になる。"""
    ppm = np.array([8.0, 5.0, 3.0, 1.0])
    for new in ({"size": 65536}, {"left": 10.0, "width": 10.0}, {"size": 16384, "left": 11.0, "width": 12.0}):
        editor = opened(folder.process())
        m = editor.m
        m.set_pivot(m.index(3.88))
        m.set_phase(12.0, 40.0)
        kept = {}
        for kind, values in (("points", {"points": [[m.index(9), 5.0], [m.index(4), 9.0], [m.index(0.5), 2.0]]}),
                             ("terms", {"terms": [1.0, 2.0, -3.0, 0.5, 4.0]}),
                             ("auto", {"terms": [1.0, 2.0, -3.0, 0.5, 4.0, 0.7]})):
            m.set_baseline(kind, applied=True, **values)
            kept[kind] = (saved(editor), curve(m, ppm))
        folder.process(**new)
        for kind, (data, expected) in kept.items():
            again = reopen(data)
            s = again.m.state
            assert float(again.m.ppm(s["pivot"])) == pytest.approx(3.88, abs=1e-3)
            angle = s["p0"] + s["p1"] * (again.m.index(ppm) - s["pivot"]) / again.m.size
            assert angle == pytest.approx(12 + 40 * (3.88 - ppm) / syn.WIDTH, abs=0.01)
            assert curve(again.m, ppm) == pytest.approx(expected, abs=0.01), (kind, new)
            assert "corrections" in kinds(again)


def curve(m, ppm):
    return np.interp(m.index(ppm), np.arange(m.size), m.baseline_curve())


def test_view_fits_the_new_width(folder):
    editor = opened(folder.process())
    whole = saved(editor)
    editor.set_view(8.5, 6.5)
    part = saved(editor)
    editor.set_view(13.0, 1.0)
    wide = saved(editor)
    folder.process(size=65536, left=10.0, width=10.0)
    assert reopen(part).run.view == pytest.approx((8.5, 6.5))
    for data in (whole, wide):
        again = reopen(data)
        high, low = again.m.full_range()
        assert again.run.view[0] <= high + 1e-9 and again.run.view[1] >= low - 1e-9
    assert reopen(whole).run.view == reopen(whole).m.full_range()


# ---------------------------------------------------------------- 校正
@pytest.mark.parametrize("both", [False, True])
def test_calibrating_in_both_is_not_applied_twice(folder, both):
    editor = opened(folder.process())
    editor.edit(editor.m.calibrate, editor.m.index(3.88), 3.91)     # +0.03
    data = saved(editor)
    folder.process(sr=0.1, **({"size": 65536} if both else {}))
    editor = reopen(data)
    assert peaks(editor.m)[-1] == pytest.approx(3.91, abs=0.001)    # 選ぶまでは保存したときの ppm
    assert "calibration" in kinds(editor)
    editor.answer("calibration", "topspin")
    assert peaks(editor.m)[-1] == pytest.approx(3.98, abs=0.001) and editor.m.state["shift"] == 0
    assert "calibration" not in kinds(editor)
    editor.undo()
    assert peaks(editor.m)[-1] == pytest.approx(3.91, abs=0.001)

    editor = reopen(data)
    editor.answer("calibration", "keep")
    assert peaks(editor.m)[-1] == pytest.approx(3.91, abs=0.001) and not editor.m.can_undo()
    again = reopen(saved(editor))
    assert peaks(again.m)[-1] == pytest.approx(3.91, abs=0.001) and "calibration" not in kinds(again)


def test_the_same_calibration_in_both_needs_no_question(folder):
    editor = opened(folder.process())
    editor.edit(editor.m.calibrate, editor.m.index(3.88), 3.98)
    data = saved(editor)
    folder.process(sr=0.1)
    editor = reopen(data)
    assert peaks(editor.m)[-1] == pytest.approx(3.98, abs=0.001) and kinds(editor) == []
    assert editor.m.state["shift"] == 0


def test_only_the_offset_was_rewritten(folder, tmp_path):
    """SF が同じでも、1r が同じなら校正だけの違い。"""
    editor = opened(folder.process())
    editor.edit(editor.m.calibrate, editor.m.index(3.88), 3.91)
    data = saved(editor)
    procs = tmp_path / "sample" / "10" / "pdata" / "1" / "procs"
    procs.write_text(re.sub(r"OFFSET= .*", "OFFSET= 14.1", procs.read_text()))
    editor = reopen(data)
    assert peaks(editor.m)[-1] == pytest.approx(3.91, abs=0.001) and kinds(editor) == ["calibration"]
    editor.answer("calibration", "topspin")
    assert peaks(editor.m)[-1] == pytest.approx(3.98, abs=0.001)


def test_calibrating_again_before_answering(folder):
    editor = opened(folder.process())
    editor.edit(editor.m.calibrate, editor.m.index(3.88), 3.91)
    data = saved(editor)
    folder.process(sr=0.1)
    data = saved(reopen(data))
    folder.process(sr=0.2)
    editor = reopen(data)
    assert kinds(editor) == ["calibration"] and peaks(editor.m)[-1] == pytest.approx(3.91, abs=0.001)
    editor.answer("calibration", "keep")
    assert peaks(editor.m)[-1] == pytest.approx(3.91, abs=0.001)


# ---------------------------------------------------------------- 位相・ベースラインが TopSpin でも変わった
def test_data_changed_under_a_correction_is_told(folder):
    editor = opened(folder.process())
    plain = saved(editor)
    editor.edit(editor.m.set_phase, 20, 0)
    turned = saved(editor)
    folder.process(change=lambda z: z * np.exp(1j * np.deg2rad(20)))
    assert kinds(reopen(plain)) == []                   # 補正をかけていなければ、二重にはならない
    editor = reopen(turned)
    assert kinds(editor) == ["corrections"]
    editor.answer("corrections", "keep")
    assert kinds(editor) == [] and editor.m.state["p0"] == 20


# ---------------------------------------------------------------- 変わっていない測定・古い保存
@pytest.mark.parametrize("old", [False, True])
def test_unchanged_measurement_opens_exactly_as_saved(folder, old):
    editor = opened(folder.process(peaks=[14.0]))       # 端のピークも
    editor.edit(editor.m.set_phase, 12.3, 45.6)
    editor.edit(editor.m.auto_baseline)
    editor.edit(editor.m.calibrate, editor.m.index(3.88), 3.9)
    datas = [saved(editor)]                          # 校正した後の、表示範囲を変えていない状態も
    for view in ((8.123, 3.21), (14.02, -1.0), (9.0, -5.0)):
        editor.set_view(*view)
        datas.append(saved(editor))
    for data in datas:
        again = reopen(without_axis(data) if old else data)
        assert again.m.state == data["runs"][0]["state"] and list(again.run.view) == data["runs"][0]["view"]
        assert (again.m.y == editor.m.y).all() and kinds(again) == []


def test_old_project_tells_only_what_can_be_known(folder):
    editor = opened(folder.process())
    whole = without_axis(saved(editor))
    editor.set_view(8, 3)
    part = without_axis(saved(editor))
    folder.process(size=65536)
    assert kinds(reopen(whole)) == ["unknown"]          # 全体を表示した幅が、点数の分だけ合わない
    assert kinds(reopen(part)) == []                    # 手がかりが無い
    folder.process(size=16384)
    editor = reopen(part)                               # 範囲の外を指す
    assert kinds(editor) == ["unknown"] and kinds(reopen(whole)) == ["unknown"]
    editor.answer("unknown", "topspin")
    assert editor.m.state["integrals"] == [] and kinds(editor) == []


def test_broken_record_still_opens(folder):
    data = without_axis(saved(opened(folder.process())))
    data["runs"][0]["state"]["reference"] = [9, 3.0]
    editor = reopen(data)
    assert editor.m.state["reference"] == [0, 1.0] and kinds(editor) == ["unknown"]


def test_missing_folder_keeps_the_record(folder, tmp_path):
    data = saved(opened(folder.process()))
    shutil.move(str(tmp_path / "sample"), str(tmp_path / "away"))
    editor = reopen(data)
    assert editor.m is None and saved(editor) == data
    path = folder.process(size=65536)
    editor.select(editor.add(path))                     # 同じ場所に戻ってきた測定を開く
    assert peaks(editor.m) == pytest.approx(PEAKS, abs=0.0015) and kinds(editor) == ["positions"]

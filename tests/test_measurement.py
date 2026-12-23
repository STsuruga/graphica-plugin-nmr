import json

import pytest
import synthetic as syn
from nmr.bruker import find_spectra, read_spectrum
from nmr.measurement import Measurement, format_ppm
from nmr.references import nucleus_label, references, solvent_label, solvent_reference

RANGES = [(7.90, 7.78), (7.00, 6.88), (3.98, 3.78)]


@pytest.fixture
def m(tmp_path):
    folder = syn.write(tmp_path, intrng=RANGES, values=[2.004, 1.99, 3.0], peaks=[3.88, 6.95])
    return Measurement(read_spectrum(find_spectra(str(folder))[0]))


def open_like(m, state):
    return Measurement(m.raw, json.loads(json.dumps(state)))


def test_takes_over_topspin(m):
    assert m.integral_values() == pytest.approx([2, 2, 3], abs=0.05)
    assert m.state["reference"] == [2, 3.0]         # いちばん整数に近い値
    assert [float(m.ppm(p)) for p in m.state["peaks"]] == pytest.approx([6.95, 3.88])
    assert (m.y == m.raw.real).all()


def test_undo_redo_and_reset(m):
    before = json.dumps(m.state)
    m.remember()
    m.turn(0, 30)
    y = m.y
    m.undo()
    assert json.dumps(m.state) == before and (m.y == m.raw.real).all() and not m.can_undo()
    m.redo()
    assert (m.y == y).all()
    m.reset()
    assert m.state == m.original and m.can_undo()


def test_unchanged_action_leaves_no_history(m):
    m.remember()
    m.forget_unchanged()
    assert not m.can_undo()


def test_calibration_moves_integrals_and_peaks_together(tmp_path):
    z = syn.spectrum(noise=0.002, shift=0.05) * 1e6
    folder = syn.write(tmp_path, z, intrng=[(a + 0.05, b + 0.05) for a, b in RANGES], peaks=[3.93])
    m = Measurement(read_spectrum(find_spectra(str(folder))[0]))
    values = m.integral_values()
    index = m.find_solvent()
    assert float(m.ppm(index)) == pytest.approx(7.31, abs=0.001)
    m.calibrate(index, m.solvent.ppm)
    assert float(m.ppm(m.state["peaks"][0])) == pytest.approx(3.88, abs=0.002)
    assert float(m.ppm(m.state["integrals"][2][0])) == pytest.approx(3.98, abs=0.002)
    assert m.integral_values() == values


def test_solvent_multiplet_uses_the_center_line(tmp_path):
    lines = [(39.52 + (k - 3) * 0.167, w, 2.0) for k, w in enumerate((1, 3, 6, 7, 6, 3, 1))] + [(130.0, 2, 2.0)]
    z = syn.spectrum(lines, left=220, width=235, sf=125.76, noise=0.0005, shift=0.3) * 1e6
    folder = syn.write(tmp_path, z, nucleus="13C", solvent="DMSO", left=220, width=235, sf=125.76)
    m = Measurement(read_spectrum(find_spectra(str(folder))[0]))
    assert float(m.ppm(m.find_solvent())) == pytest.approx(39.82, abs=0.02)


def test_solvent_not_found(tmp_path):
    z = syn.spectrum([(3.88, 3, 1.2)], noise=0.002) * 1e6
    for name, solvent in (("a", "CDCl3"), ("b", "unknown")):
        folder = syn.write(tmp_path, z, name=name, solvent=solvent)
        assert Measurement(read_spectrum(find_spectra(str(folder))[0])).find_solvent() is None


def test_integral_editing(m):
    m.set_reference(0, 4)
    assert m.integral_values()[0] == pytest.approx(4)
    m.split_integral(2, m.index(3.88))
    assert len(m.state["integrals"]) == 4
    assert sum(m.integral_values()[k] for k in (2, 3)) == pytest.approx(6, abs=0.1)
    m.remove_integrals([0])
    assert m.state["reference"] == [0, 4.0] and len(m.state["integrals"]) == 3
    m.set_reference(2)
    m.remove_integrals([0])
    assert m.state["reference"] == [1, 4.0]         # 番号が詰まっても同じ範囲を指す
    m.remove_integrals([0, 1])
    assert m.state["integrals"] == [] and m.state["reference"] is None and m.integral_values() == []
    m.add_integral(m.index(3.78), m.index(3.98))
    assert m.state["reference"] == [0, 1.0] and m.state["integrals"][0][0] < m.state["integrals"][0][1]


def test_edges_do_not_cross(m):
    a, b = m.state["integrals"][0]
    m.move_edge(0, 0, b + 500)
    assert m.state["integrals"][0] == [b - 2, b]
    m.move_edge(0, 1, 0)
    assert m.state["integrals"][0][1] > m.state["integrals"][0][0]


def test_auto_integrals(m):
    m.auto_integrals(2.0)
    centers = [float(m.ppm((a + b) / 2)) for a, b in m.state["integrals"]]
    assert centers == pytest.approx([7.84, 6.94, 3.88, 1.56], abs=0.02)
    m.set_reference(2, 3)
    assert m.integral_values()[:3] == pytest.approx([2, 2, 3], abs=0.12)


def test_peaks(m):
    m.auto_peaks(2.0)
    assert len(m.state["peaks"]) == 6 and not any(map(m.is_solvent, m.state["peaks"]))
    m.auto_peaks(2.0, skip_solvent=False)
    assert len(m.state["peaks"]) == 7
    assert m.pick_box(m.index(7.9), m.index(7.8), 0.99 * m.top) == 0     # 囲んだ範囲だけを置き換える
    assert len(m.state["peaks"]) == 5
    m.add_peak(m.state["peaks"][0])
    assert len(m.state["peaks"]) == 5
    m.remove_peaks(m.peaks_between(m.index(7.0), m.index(6.9)))
    assert len(m.state["peaks"]) == 3


def test_baseline_draft_changes_nothing_until_applied(m):
    m.add_baseline_point(1000)
    m.add_baseline_point(20000)
    assert m.baseline_curve() is not None and (m.y == m.phased).all()
    b = m.state["baseline"]
    m.set_baseline(b["kind"], b["terms"], [[1000, 5.0], [20000, 5.0]], True)
    assert (m.y == m.phased - 5).all()


def test_state_survives_json(m):
    m.set_phase(12.5, -3)
    m.auto_baseline()
    m.calibrate(100, 13.9)
    again = open_like(m, m.state)
    assert again.state == m.state and (again.y == m.y).all()


def test_saved_state_that_does_not_fit_is_cleaned(m):
    state = {**m.state, "peaks": [5.0, 1e9], "integrals": [[1, 2e9], [10, 20]], "reference": [0, 3.0]}
    clean = open_like(m, state).state
    assert clean["peaks"] == [5.0] and clean["integrals"] == [[10.0, 20.0]] and clean["reference"] == [0, 1.0]
    assert open_like(m, {}).state["p0"] == 0


def test_labels():
    assert format_ppm(-0.0004, 3) == "0.000" and format_ppm(-0.004, 2) == "0.00"
    assert format_ppm(-0.5, 1) == "-0.5" and format_ppm(-10, 0) == "-10"
    assert nucleus_label("13C") == "¹³C" and solvent_label("CDCl3") == "CDCl₃"
    assert solvent_reference("1H", "CDCl3").ppm == 7.26 and solvent_reference("13C", "DMSO").ppm == 39.52
    assert solvent_reference("19F", "CDCl3") is None and references("19F") == []

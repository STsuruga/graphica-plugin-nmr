import numpy as np
import pytest
from conftest import requires_graphica

pytestmark = requires_graphica
pytest.importorskip("graphica.plugin.testing")

import synthetic as syn  # noqa: E402
from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402
from nmr import plot_types  # noqa: E402
from nmr.bruker import find_spectra, read_spectrum  # noqa: E402
from nmr.datasets import INTEGRAL_COL, INTENSITY_COL, PPM_COL, SendOptions, build_datasets  # noqa: E402
from nmr.measurement import Measurement  # noqa: E402

RANGES = [(7.90, 7.78), (7.00, 6.88), (3.98, 3.78)]
VIEW = (9.0, 1.0)


@pytest.fixture
def m(tmp_path):
    folder = syn.write(tmp_path, intrng=RANGES, values=[2.004, 1.99, 3.0], peaks=[3.88, 6.95, 13.5])
    return Measurement(read_spectrum(find_spectra(str(folder))[0]))


def test_spectrum_keeps_intensity_and_ascending_x(m):
    spectrum, integrals, peaks = build_datasets(m, VIEW, SendOptions(), "#123456")
    x, y = spectrum.df[PPM_COL].to_numpy(), spectrum.df[INTENSITY_COL].to_numpy()
    assert (np.diff(x) > 0).all() and x[0] >= 1.0 and x[-1] <= 9.0
    assert y.max() == m.y.max()                     # 強度はそのまま
    assert spectrum.color == "#123456" and spectrum.source_file == m.raw.path
    assert integrals.plot_type == plot_types.INTEGRAL and peaks.plot_type == plot_types.PEAKS
    assert list(peaks.df[plot_types.LABEL_COL]) == ["3.88", "6.95"]      # 範囲の外(13.5)は送らない
    assert len([t for t in integrals.df[plot_types.VALUE_COL] if t]) == 3


def test_options(m):
    only = build_datasets(m, VIEW, SendOptions(integrals=False, peaks=False, whole_range=True, normalize=True), "#000000")
    assert len(only) == 1 and len(only[0].df) == m.size and only[0].df[INTENSITY_COL].max() == pytest.approx(100)
    line = build_datasets(m, VIEW, SendOptions(integral_style="line", values=False), "#000000")[1]
    assert np.nanmax(line.df[INTEGRAL_COL]) < 0 and not any(line.df[plot_types.VALUE_COL])
    with pytest.raises(ValueError):
        build_datasets(m, (60.0, 50.0), SendOptions(), "#000000")


def test_options_from_settings():
    options = SendOptions(integral_style="line", peaks=False)
    assert SendOptions.from_dict(options.to_dict()) == options
    assert SendOptions.from_dict(None) == SendOptions()
    assert SendOptions.from_dict({"integral_style": "x", "peaks": 3, "other": True}) == SendOptions()


@pytest.mark.parametrize("style", ["curve", "line"])
def test_drawing(m, style):
    """本体が呼ぶのと同じ形で描け、画素が出る。"""
    figure = Figure(figsize=(5, 4))
    canvas, ax = FigureCanvasAgg(figure), figure.add_subplot()
    spectrum, integrals, peaks = build_datasets(m, VIEW, SendOptions(integral_style=style), "#000000")
    ax.plot(spectrum.x_data, spectrum.y_data, color="#ffffff")
    assert plot_types.draw_integral(integrals, ax, integrals.x_data, integrals.y_data) is not None
    assert plot_types.draw_peaks(peaks, ax, peaks.x_data, peaks.y_data) is not None
    assert [line.get_label() for line in ax.lines if not line.get_label().startswith("_")] == []
    peaks.hide_from_legend = False
    assert plot_types.draw_peaks(peaks, Figure().add_subplot(), peaks.x_data, peaks.y_data).get_label() == peaks.name
    ax.set_xlim(9, 1)
    canvas.draw()
    red, green, blue = (np.asarray(canvas.buffer_rgba())[..., k].astype(int) for k in range(3))
    assert (green > red + 40).sum() > 50            # 積分の緑
    assert ax.get_ylim()[1] > 1.3 * m.y.max()       # ラベルの分だけ上が空く


def test_labels_are_dropped_when_rows_do_not_match(m):
    peaks = build_datasets(m, VIEW, SendOptions(), "#000000")[2]
    ax = Figure().add_subplot()
    plot_types.draw_peaks(peaks, ax, peaks.x_data[:1], peaks.y_data[:1])       # 本体が点を除いて渡したとき
    assert [a for a in ax.artists][0]._labels == [""]


def test_spread():
    placed = plot_types.spread([10, 11, 12, 100], 10, 0, 200)
    assert (np.diff(placed) >= 10 - 1e-9).all() and placed[3] == 100 and placed[:3].mean() == pytest.approx(11)
    assert plot_types.spread([1, 2, 3], 10, 0, 200)[0] >= 0
    assert plot_types.spread([198, 199], 10, 0, 200)[-1] <= 200
    crowded = plot_types.spread(range(50), 10, 0, 100)
    assert crowded[0] >= 0 and crowded[-1] <= 100 + 1e-9
    assert plot_types.spread([], 10, 0, 100).size == 0

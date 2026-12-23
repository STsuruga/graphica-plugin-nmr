"""README の画面写真を、合成データから作る: python scripts/screenshot.py"""
import pathlib
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]

import synthetic as syn  # noqa: E402
from graphica.gui import theme  # noqa: E402  (画面写真のためだけに、本体のテーマを当てる)
from graphica.plugin.testing import FakePluginContext  # noqa: E402
from nmr.viewer import NmrPanel  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402


def quartet(center, spacing, weights, area):
    middle = (len(weights) - 1) / 2
    return [(center + (k - middle) * spacing, area * w / sum(weights), 1.2) for k, w in enumerate(weights)]


def main():
    app = QApplication([])
    theme.apply_theme(app, False)
    folder = pathlib.Path(tempfile.mkdtemp())
    lines = [(7.26, 0.3, 1.2), (2.54, 3, 1.2), (1.56, 0.2, 2.5)]
    for center, spacing, weights, area in ((7.92, 0.022, (1, 1), 2), (6.91, 0.022, (1, 1), 2),
                                           (4.10, 0.0175, (1, 3, 3, 1), 2), (1.44, 0.0175, (1, 2, 1), 3)):
        lines += quartet(center, spacing, weights, area)
    data = syn.write(folder, syn.spectrum(lines, noise=0.002) * 1e6, name="4-ethoxyacetophenone", expno="22",
                     intrng=[(7.98, 7.86), (6.97, 6.85), (4.18, 4.02), (2.59, 2.49), (1.50, 1.38)],
                     values=[2.01, 2.02, 2.01, 3.0, 3.01])
    panel = NmrPanel(FakePluginContext(data_dir=str(folder)))
    panel.open_window()
    panel.window_.resize(1280, 720)
    panel.open_folders([str(data)])
    panel.editor.auto_peaks()
    panel.editor.remove_peaks([p for p in panel.editor.m.state["peaks"] if abs(panel.editor.m.ppm(p) - 1.56) < 0.02])
    panel.editor.set_view(8.6, 0.4)
    QTest.qWait(400)
    panel.window_.grab().save(str(ROOT / "docs" / "viewer.png"))
    panel.close()


if __name__ == "__main__":
    main()

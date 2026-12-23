import os
import sys

import pytest
from conftest import requires_graphica

pytestmark = requires_graphica
testing = pytest.importorskip("graphica.plugin.testing")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_DIR = os.path.join(ROOT, "nmr")


def check_loaded(folder, tmp_path):
    """本体と同じ経路で読み、パネルまで作る(パネルの import は遅延なので、作らないと誤りが分からない)。"""
    api, record = testing.load_plugin_like_graphica(folder, work_dir=str(tmp_path))
    assert record["error"] is None and not api.registration_errors
    assert api.get_plot_type("NMR 積分") is not None and api.get_plot_type("NMR ピーク") is not None
    ctx = testing.FakePluginContext(data_dir=str(tmp_path))
    panel = next(p for p in api.get_panels() if p.name == "NMR").widget_factory(ctx)
    return ctx, panel


def test_loads_like_graphica(tmp_path):
    _ctx, panel = check_loaded(PLUGIN_DIR, tmp_path)
    assert panel.window_.canvas is not None
    panel.deleteLater()


def test_built_zip_installs_and_loads(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    from build_zip import build_plugin_zip
    zip_path = build_plugin_zip("nmr", out_dir=str(tmp_path / "dist"))
    (tmp_path / "plugins").mkdir()
    folder = testing.install_zip_like_graphica(zip_path, str(tmp_path / "plugins"))
    assert folder == "nmr"
    _ctx, panel = check_loaded(str(tmp_path / "plugins" / folder), tmp_path)
    panel.deleteLater()


def test_menu_opens_the_viewer_of_the_tab(tmp_path):
    import nmr
    from nmr.viewer import NmrPanel
    api = testing.FakeGraphicaPluginAPI(plugin_name="nmr")
    nmr.register(api)
    mine, other = (testing.FakePluginContext(data_dir=str(tmp_path)) for _ in range(2))
    panel, second = NmrPanel(mine), NmrPanel(other)
    nmr._open_viewer(mine)
    assert panel.window_.isVisible() and not second.window_.isVisible()
    stranger = testing.FakePluginContext(data_dir=str(tmp_path))
    nmr._open_viewer(stranger)
    assert stranger.messages[0][0] == "error"
    for p in (panel, second):
        p.close()
        p.deleteLater()


def test_icons_exist():
    from nmr import buttons, canvas, sidebar, viewer
    import re
    names = {i for _t, i in viewer.MODE_BUTTONS}
    for module in (canvas, sidebar, viewer):
        with open(module.__file__, encoding="utf-8") as f:
            text = f.read()
        names |= set(re.findall(r'IconButton\("[^"]*", "([a-z0-9-]+)"', text))
        names |= set(re.findall(r'load_icon\("([a-z0-9-]+)"', text))
    assert len(names) > 12
    for name in names:
        assert os.path.exists(os.path.join(buttons._ICONS_DIR, f"{name}.svg")), name

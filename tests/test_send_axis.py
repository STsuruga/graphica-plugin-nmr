"""グラフに送るときに X 軸の向きもそろえる(プラグイン API 2.4)。無い本体では、今までどおり案内だけ。"""
import json
from pathlib import Path

import pytest
from conftest import requires_graphica

pytestmark = requires_graphica
pytest.importorskip("graphica.plugin.testing")

import pandas as pd  # noqa: E402
import synthetic as syn  # noqa: E402
from graphica.plugin import Dataset  # noqa: E402
from graphica.plugin.testing import FakePluginContext  # noqa: E402
from nmr import send_dialog  # noqa: E402
from nmr.sidebar import Text  # noqa: E402
from nmr.viewer import NmrPanel  # noqa: E402

HOST_HAS_IT = hasattr(FakePluginContext, "set_x_axis_inverted")


class OldContext(FakePluginContext):
    """API 2.3 までの本体。"""

    @property
    def set_x_axis_inverted(self):
        raise AttributeError("set_x_axis_inverted")


class NewContext(FakePluginContext):
    """API 2.4 の本体。テストに使う本体にあればその実装を、なければ同じ決まりの代わりを使う。"""

    if not HOST_HAS_IT:
        def __init__(self, *args, subplots=1, **kwargs):
            super().__init__(*args, **kwargs)
            self.x_axis_inverted = [False] * subplots

        def set_x_axis_inverted(self, inverted, subplot=0, description=None):
            if not 0 <= subplot < len(self.x_axis_inverted):
                raise ValueError(subplot)
            if self.x_axis_inverted[subplot] != bool(inverted):
                self.x_axis_inverted[subplot] = bool(inverted)
                self._record_undo(description or "X 軸の向き")


@pytest.fixture
def open_panel(tmp_path):
    panels = []

    def make(kind, **kwargs):
        (tmp_path / "settings").mkdir(exist_ok=True)
        ctx = kind(data_dir=str(tmp_path / "settings"), **kwargs)
        folder = syn.write(tmp_path / f"data{len(panels)}", intrng=[(7.90, 7.78)], values=[2.0], peaks=[7.85])
        panel = NmrPanel(ctx)
        panels.append(panel)
        panel.open_folders([str(folder)])
        return ctx, panel
    yield make
    for panel in panels:
        panel.close()
        panel.deleteLater()


@pytest.fixture
def send(monkeypatch):
    """「グラフに送る」を押し、開いた画面で act をして「送る」。画面の様子を返す。"""
    def run(panel, act=lambda dialog: None, accept=True):
        seen = {}

        def execute(dialog):
            act(dialog)
            seen["switch"] = None if dialog.direction is None else dialog.direction.isChecked()
            seen["text"] = "\n".join(t.text() for t in dialog.findChildren(Text) if not t.isHidden())
            return dialog.DialogCode.Accepted if accept else dialog.DialogCode.Rejected
        monkeypatch.setattr(send_dialog.SendDialog, "exec", execute)
        panel.send()
        return seen
    return run


def other(subplot=0):
    ds = Dataset(name="温度", df=pd.DataFrame({"時間": [0.0, 1.0], "温度": [20.0, 25.0]}),
                 x_col_name="時間", y_col_name="温度")
    ds.subplot_target = subplot
    return ds


def saved(ctx):
    return json.loads((Path(ctx.data_dir) / "settings.json").read_text(encoding="utf-8"))["send"]


def test_sending_also_turns_the_axis_in_one_undo(open_panel, send):
    ctx, panel = open_panel(NewContext)
    seen = send(panel)
    assert seen["switch"] is True and "軸を反転" not in seen["text"]
    assert len(ctx.datasets()) == 3 and ctx.x_axis_inverted == [True]
    assert ctx.undo_descriptions == ["[NMR] スペクトルを追加"]


def test_the_subplot_is_the_one_of_the_data(open_panel):
    ctx, panel = open_panel(NewContext, subplots=2)
    panel.add_to_graph([other(subplot=1)], invert=True)
    assert ctx.x_axis_inverted == [False, True]


def test_turned_off_is_remembered(open_panel, send):
    ctx, panel = open_panel(NewContext)
    seen = send(panel, lambda dialog: dialog.direction.setChecked(False))
    assert ctx.x_axis_inverted == [False] and len(ctx.datasets()) == 3
    assert "軸を反転" in seen["text"]
    assert saved(ctx)["invert_x"] is False
    assert send(panel, accept=False)["switch"] is False


def test_off_by_default_when_the_graph_has_other_data(open_panel, send):
    ctx, panel = open_panel(NewContext, datasets=[other()])
    seen = send(panel)
    assert seen["switch"] is False and "NMR 以外のデータ" in seen["text"]
    assert ctx.x_axis_inverted == [False]
    assert saved(ctx)["invert_x"] is True           # この図だけのことなので、次からの既定は変えない
    send(panel, lambda dialog: dialog.direction.setChecked(True))
    assert ctx.x_axis_inverted == [True]


@pytest.mark.parametrize("existing", ["nmr", "derived", "elsewhere"])
def test_on_by_default_when_the_others_do_not_matter(open_panel, send, existing):
    ctx, panel = open_panel(NewContext, subplots=2)
    if existing == "elsewhere":
        ctx.add_dataset(other(subplot=1))
    else:
        send(panel)
        if existing == "derived":                   # 本体の計算で作ったものには、作ったプラグインの名前が付かない
            for ds in ctx.datasets():
                ds.source_plugin = None
    assert send(panel)["switch"] is True


def test_older_graphica_keeps_the_guide(open_panel, send):
    ctx, panel = open_panel(OldContext)
    seen = send(panel)
    assert seen["switch"] is None and "「軸を反転」をオンに" in seen["text"]
    assert len(ctx.datasets()) == 3 and ctx.undo_descriptions == ["[NMR] スペクトルを追加"]
    assert saved(ctx)["invert_x"] is True


@pytest.mark.skipif(not HOST_HAS_IT, reason="この本体のプラグイン API は 2.3 まで")
def test_with_the_context_of_this_graphica(open_panel, send):
    ctx, panel = open_panel(FakePluginContext)
    send(panel)
    assert ctx.x_axis_inverted == [True] and len(ctx.undo_descriptions) == 1

"""NMR パック(Graphica プラグイン、P-310)。"""
from .plot_types import INTEGRAL, PEAKS, draw_integral, draw_peaks

OPEN_MENU = "NMR ビューアを開く"
PANEL_NAME = "NMR"


def _open_viewer(ctx):
    """このタブの NMR ビューアを開く。ビューアはタブごとのパネルが持っている。"""
    from .viewer import panel_for
    panel = panel_for(ctx)
    if panel is None:
        ctx.show_error("このタブの NMR ビューアが見つかりません。左端の帯の「プラグイン」ページの NMR から開いてください。",
                       "NMR パック")
        return
    panel.open_window()


def _create_panel(ctx):
    from .viewer import NmrPanel
    return NmrPanel(ctx)


def register(api):
    api.register_plot_type(INTEGRAL, draw_integral)
    api.register_plot_type(PEAKS, draw_peaks)
    api.register_panel(PANEL_NAME, _create_panel, area="right")
    api.register_menu_action(OPEN_MENU, _open_viewer)

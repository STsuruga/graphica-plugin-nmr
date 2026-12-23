"""どのプロジェクトでも使う設定(最後に開いた場所、送るときの選び方)。プラグイン用のフォルダに JSON で置く。"""
import json
import os

_FILE = "settings.json"


def load_settings(folder):
    try:
        with open(os.path.join(folder, _FILE), encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(folder, settings):
    """保存できなくても操作は続けられるので、失敗は知らせない。"""
    path = os.path.join(folder, _FILE)
    try:
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(settings, f, ensure_ascii=False, indent=1)
        os.replace(path + ".tmp", path)
    except OSError:
        pass

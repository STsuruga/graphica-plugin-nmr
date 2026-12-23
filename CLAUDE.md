# NMR パック(P-310)の決まり

Graphica のプラグイン。Bruker TopSpin の処理済み1次元 NMR(¹H・¹³C)を読み、補正・積分・ピーク検出をして本体のグラフに送る。
本体のガイドは Graphica の `Graphica_project/docs/plugin_development.md`。

## 開発

- 環境: `python -m venv .venv` に、本体(プラグイン API 2.3 = v2.8.0 以上)と `requirements-dev.txt` を入れる。
- テスト: `bash scripts/run_tests.sh`(ファイルごとに別プロセスで並列)。配布の zip: `python scripts/build_zip.py --all`。
- 使えるのは本体が同梱するものだけ(PySide6 / matplotlib / numpy / pandas / scipy と標準ライブラリ)。
  scipy は配布版に入っている `signal` / `optimize` / `interpolate` だけ。nmrglue などは使わない。
- プラグイン内は相対 import。本体から import してよいのは `graphica.plugin` / `.testing` / `.ui` だけ。
- **研究データをリポジトリ・画面写真・テストに入れない。** テストは `tests/synthetic.py` の合成データで行う。

## 作り

| ファイル | 役割 |
|---|---|
| `bruker.py` | 測定フォルダを探す・読む(書き込まない) |
| `process.py` | 位相・ベースライン・積分・ピークの計算(numpy / scipy だけ) |
| `measurement.py` | 1つの測定の補正の値(state)と履歴。Qt にも本体にも依存しない |
| `editor.py` | 開いている測定・モード・選択。画面の部品はこれだけを見る |
| `canvas.py` / `sidebar.py` / `viewer.py` | スペクトル / 右の欄 / ウィンドウとパネル |
| `datasets.py` / `plot_types.py` / `send_dialog.py` | 本体に渡す Dataset / 本体での描き方 / 送る画面 |

- 位置(積分の範囲・ピーク・基準・ベースラインの点)は **ppm ではなく点の番号** で持つ。校正は軸をずらすだけなので、一緒に動く。
- state は JSON にできる値だけ。元に戻す操作とプロジェクトへの保存が同じものを使う。項目を足すときは `_checked` で既定値を補う。
- 送る前のプレビューは、本体が呼ぶのと同じ描画関数で描く。
- 強度は `NC_proc` を戻した値のまま送る(定量に使うため、既定では規格化しない)。

## 計算で確かめたこと(実データ17件、TopSpin の結果と比較)

- 1i の符号は 1r の Hilbert 変換の逆符号(相関 0.99 以上)。位相の式は `r' = r·cos t − i·sin t`。
- 積分比は TopSpin の integrals.txt と、ほとんどが 0.3% 以内で一致。
- 自動位相は、人が合わせた位相との差が主なピークで中央値 約1°(エントロピー最小化は合わない測定が多かった)。
- 自動ベースラインは5次。歪みがピークの3%あっても、雑音の数倍まで戻る。
- ピーク検出のしきい値は雑音の倍数ではなく最大に対する %(雑音基準だと数百個になる)。

## 決めた仕様(変えるときはユーザーに確認)

- 測定フォルダを開いただけでは何も補正しない。TopSpin の積分・ピークは引き継ぐ。
- 位相を変えてもベースラインは自動でかけ直さない。
- v0.1 は処理済みデータだけ。v0.2 で fid から、v1.0 で重ね書き・多重度と J 値・論文用の記載文。
  2次元 NMR・シフト予測・他社の形式・TopSpin への書き戻しは入れない。
- 本体の軸の反転はプラグインから変えられない(API に無い)ので、送ったあとに利用者が切り替える。

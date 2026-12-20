# VPlot

アナログ回路シミュレーション波形ビューア。IEEE準拠のSI接頭辞フォーマットに対応。

Cadence Virtuoso、HSPICE、LTspiceなどのシミュレーション結果を素早く確認・論文用に出力するためのツールです。

## 特徴

- **IEEE準拠のSI接頭辞表示** — 目盛りは数値のみ（0, 5, 10...）、単位接頭辞（n, u, m...）は軸ラベルに表示（例：`time [ns]`、`[mV]`）。ズーム時に自動更新。
- **複数フォーマット対応** — CSV, VCSV (Virtuoso), Spectre PSF ASCII, TSV, DAT
- **ヘッドレスコマンド** — `vplot render` / `inspect` / `schema` でディスプレイなしに図の出力と確認ができます（スクリプト・AI エージェント向け）
- **CJK対応** — 中国語・日本語の信号名がレジェンド・ラベルに正しく表示
- **サブプロット分割・結合** — 信号を右クリックで独立サブプロットに分割（Virtuoso風）、または結合
- **信号削除** — 右クリックで個別の信号をビューから削除（Virtuoso風）
- **ラベル編集** — レジェンドのダブルクリックで名前変更、ツールバーから軸ラベル編集
- **ズーム履歴** — Back/Fwdボタンでズーム履歴を前後に移動
- **カーソル測定** — 2点クリックでΔxとΔyを表示。時間軸ではΔxの逆数も周波数として表示
- **論文用エクスポート** — PNG、PDF、SVG、EPS。IEEEの段幅・任意サイズ・300/600 dpiに対応
- **スタイル設定** — 閉じた枠（既定）、補助目盛り、サンセリフ・セリフ、凡例位置・枠、Okabe–Ito配色、フォントサイズ、線幅、太字、白黒線種、グリッド切替（外観変更時にズームを保持）
- **対数軸** — Log X / Log Y で正の値を表示。周波数軸を持つボード線図にも対応

## インストール

### Linux

```bash
git clone https://github.com/sockepler/VPlot.git
cd VPlot
chmod +x install.sh
./install.sh
```

インストール後の起動コマンド：

```bash
vp
```

> `vp` が見つからない場合、`~/.local/bin` をPATHに追加：
> ```bash
> echo 'export PATH="$HOME/.local/bin:$PATH"' >> ~/.bashrc
> source ~/.bashrc
> ```

**前提条件**：tkinterが必要です：
| ディストロ | コマンド |
|---|---|
| Ubuntu / Debian | `sudo apt install python3-tk` |
| Fedora / RHEL | `sudo dnf install python3-tkinter` |
| Arch | `sudo pacman -S tk` |

### Windows

`VPlot.bat` をダブルクリックで起動できます。

または、インストールして `vp` コマンドで起動：

```cmd
pip install .
vp
```

### ソースから直接実行（インストール不要）

```bash
pip install numpy pandas matplotlib
python -m vplot
```

## 使い方

### ファイルを開く

起動後、**Open** ボタンまたは `Ctrl+O` でファイルを選択。ファイルを指定して起動することもできます。

```bash
vplot examples/demo_waveform.vcsv
```

### 対応フォーマット

| フォーマット | 拡張子 | ソース |
|---|---|---|
| CSV | `.csv` | LTspice, HSPICE, 汎用 |
| VCSV | `.vcsv` | Cadence Virtuoso ViVA のエクスポート、または下記の注釈付き CSV |
| PSF ASCII | `.psf`, `.ac`, `.tran`, `.dc` | Spectre の `-format psfascii` 出力（内容で判別） |
| テキスト | `.txt .dat .tsv` | タブ/スペース/カンマ区切り |

1 列目が X です。X 軸のラベルは 1 列目の見出しから決まります。`time` は秒、`freq` は Hz、
`vin (V)` や `vin [V]` は単位付き、`code` などその他の名前はそのまま表示します。
見出し行のないファイルは `x, y1, y2, ...`（最後のコメント行 `# time vout` があればその名前）で読み込みます。
`;` またはタブ区切りのファイルでは小数点にカンマを使えます。
SI 接頭辞を付けない単位（単位なし、dB、deg、LSB、%）の軸は、目盛りの値をそのまま表示します。

### ツールバー

| ボタン | 機能 |
|---|---|
| **Select** | デフォルトモード — マウスオーバーで座標表示 |
| **Pan** | ドラッグで画面移動 |
| **Zoom** | 矩形ドラッグでズーム |
| **Cursor** | クリックで測定マーカー配置（最大2点） |
| **Home** | 全軸オートスケール |
| **Back / Fwd** | ズーム履歴を前後移動 |
| **PNG/PDF/SVG/EPS** | 用紙サイズなどを選択して現在の表示をエクスポート |

### レンジツールバー

- **X label / Y label**：軸ラベルのテキストを編集（Enterで適用）
- **X range / Y range**：SI接頭辞付きで値を入力（`5n`、`2.5u`、`100m`）してApplyクリック。対数軸の範囲には正の値を入力。
- **Auto**：その軸をオートスケールに戻す
- **◄ ►**：サブプロット切替（Y range編集用）

### 信号パネル

- **チェックボックス**：信号の表示/非表示
- **ラベルクリック**：測定対象信号を選択
- **ラベルダブルクリック**：信号名を変更
- **右クリック**：サブプロットに分割、他のサブプロットに結合、またはビューから削除

### スタイルと対数軸

**Box frame** で四辺を囲み、内向きの目盛りを四辺に表示します。
目盛りの数値は左と下に表示されます。**Minor ticks** を有効にすると、
線形軸には補助目盛り、対数軸には各桁に2–9の補助目盛りが表示されます。
対数軸は単位の接頭辞を変えずに10のべき乗で表示し、ゼロ以下の点を省きます。
符号付きの利得（dB）や位相のグラフでは **Log X** を有効にし、Y軸は線形で表示します。

**Font** で Sans / Serif、**Legend** で凡例の位置、**Legend frame** で凡例枠を設定できます。
**Palette** で既存の配色と Okabe–Ito を選べます。グリッドや凡例全体の表示は **View** メニューで切り替えます。

### 論文用エクスポートとコマンドライン

**Current window**、**IEEE single column**（3.5インチ）、**IEEE double column**
（7.16インチ）、**Custom** から選べます。段幅のプリセットではサブプロット数に応じて高さを設定し、初期値は文字サイズ8 pt、線幅1 ptです。
段幅プリセットとカスタム出力では両方の値を編集できます。Current windowではビューアーの値を使用します。
表示中の信号・ラベル・軸範囲を保持して出力し、カーソルと十字線は除きます。
PDFの文字は選択可能です。SVGでは文字をテキストのまま保持するか、パスに変換できます。

ウィンドウを開かずに出力する例：

```bash
vplot examples/demo_waveform.vcsv --export waveform.pdf --width-in 3.5 --font serif --minor
vplot ac.csv --export bode.png --logx --minor --width-in 7.16 --dpi 600
```

`--signals 'V(out+),V(diff)'` で入力ファイル内の信号名を指定できます。
CLIでもIEEEの段幅では文字サイズ8 pt、線幅1 ptが既定値です。`--font-size` と `--line-width` で変更できます。
`--height-in` で高さを指定でき、`--style open`、`--no-grid`、`--palette okabe-ito`、
`--svg-text` などで出力を調整できます。`vplot --help` に全設定が表示されます。
`vp` と `python -m vplot` も同じ引数を受け取ります。

### ショートカットキー

| キー | 機能 |
|---|---|
| `Ctrl+O` | ファイルを開く |
| `Home` | 全軸オートスケール |

### スクリプト・AI エージェント向けコマンド

ディスプレイなしで動作し、GUI を読み込みません。詳細は `README.md` の
"Commands for scripts and agents" と `skills/vplot/SKILL.md` を参照してください。

```bash
vplot inspect ac1.ac --json
vplot render ac1.ac -o bode.svg -s 'db20(out)=Gain' -s 'phase(out)=Phase' --preview --json
vplot render figures.json --json
vplot schema
```

### 1.3.0 の変更点

- ヘッドレスコマンド `vplot render` / `inspect` / `schema` / `mcp` を追加しました。`vplot FILE --export OUT` は従来どおりです。
- Spectre PSF ASCII（`ac1.ac`、`tran.tran`、`dcop.dc` など）と Virtuoso ViVA の VCSV を読み込めます。
- CSV の X 軸ラベルは 1 列目の見出しになりました。以前は周波数以外の列をすべて `time [s]` と表示していました。
- 単位なし、または dB・deg・LSB・% の軸は、自動ラベルのとき目盛りの値をそのまま表示します。以前はラベルに現れない SI スケールで割った値を表示していました。
- 見出し行のない CSV でも 1 行目のデータを失いません。
- Windows では `vplot` がコンソールコマンドになりました。コンソールなしで起動するには `vplotw` を使います。

## ライセンス

MIT

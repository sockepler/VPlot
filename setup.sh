#!/usr/bin/env bash
# ──────────────────────────────────────────────
# VPlot ワンクリックインストールスクリプト
# 対象環境: RHEL 8 / 9 系 (dnf) + Python 3.12
# 注意: システムパッケージのインストールに su 権限が必要です
# ──────────────────────────────────────────────
set -e

PY=/usr/bin/python3.12
VPLOT_DIR="$(cd "$(dirname "$0")" && pwd)"

echo "╔══════════════════════════════════════╗"
echo "║   VPlot セットアップ                 ║"
echo "╚══════════════════════════════════════╝"
echo ""

# ─── 1. Python 3.12 の確認 ───
if [ ! -x "$PY" ]; then
    echo "[X] $PY が見つかりません"
    exit 1
fi
echo "[+] Python: $($PY --version)"

# ─── 2. pip と tkinter の確認、不足分を自動インストール ───
NEED_PIP=0
NEED_TK=0
$PY -m pip --version &>/dev/null || NEED_PIP=1
$PY -c "import tkinter" &>/dev/null || NEED_TK=1

if [ "$NEED_PIP" -eq 1 ] || [ "$NEED_TK" -eq 1 ]; then
    PKGS=""
    [ "$NEED_PIP" -eq 1 ] && PKGS="$PKGS python3.12-pip"
    [ "$NEED_TK"  -eq 1 ] && PKGS="$PKGS python3.12-tkinter"
    echo "[!] 不足しているシステムパッケージ:$PKGS"
    echo "    'su -c' でインストールします。root パスワードを入力してください。"
    su -c "dnf install -y$PKGS"
else
    echo "[+] pip と tkinter は既にインストール済みです"
fi

# ─── 3. インストール結果の検証 ───
$PY -c "import tkinter" || { echo "[X] tkinter が見つかりません"; exit 1; }
$PY -m pip --version    || { echo "[X] pip が見つかりません";    exit 1; }
echo "[+] tkinter OK"
echo "[+] pip OK"

# ─── 4. VPlot を ~/.local 配下にインストール ───
echo "[+] $VPLOT_DIR から VPlot をインストール中..."
$PY -m pip install --user --upgrade "$VPLOT_DIR"

# ─── 5. PATH の確認とメッセージ表示 ───
USER_BIN="$($PY -m site --user-base)/bin"
echo ""
if command -v vp &>/dev/null; then
    echo "╔════════════════════════════════════════════╗"
    echo "║  インストール完了！  起動コマンド: vp      ║"
    echo "╚════════════════════════════════════════════╝"
    vp --help 2>&1 | head -5 || true
else
    echo "[!] 'vp' コマンドがまだ PATH に通っていません。"
    echo "    User bin: $USER_BIN"
    if echo ":$PATH:" | grep -q ":$USER_BIN:"; then
        echo "    PATH は設定済みですが、シェルが認識していません。"
        echo "    実行してください: hash -r  (または新しいシェルを開く)"
    else
        echo "    ~/.bashrc に以下を追記してください:"
        echo "      export PATH=\"$USER_BIN:\$PATH\""
        echo "    その後: source ~/.bashrc"
    fi
fi

# where-does-my-packet-go 🛰️

[English](README.en.md)

家のネットワークから外部までの経路を、**自分がアクセスを許された範囲だけ**可視化するツール群。

> 自分のマシンから traceroute し、各ホップを分類（宅内LAN → 上流 → ISP → 宛先）して、
> オフラインで開ける自己完結HTMLに描画します。自分の管理外（上流の建物共用網、他テナントの機器、
> 応答しないホップ）は **「調べられない理由」付きの破線 ❓ ノード**として表示し、スキャンは一切しません。

生成される各ページは **日本語表示がデフォルト**で、ヘッダーの **JP/EN ボタンで言語を切り替え**られます。

---

## 範囲と方針

このツール群は **自分が管理する範囲、または自分の経路上に自然に存在するものだけ** を測定します。

- ✅ このマシン、宅内LAN（`192.168.x.x`）、宛先へ向かう途中のホップ。
- ⚠️ 上流（例: 二重NATの先にある集合住宅の共用網）は **1ホップ** として「管理外」ラベルで描画。
- 🚫 その先の広がり（他テナントの機器）は **一切列挙しません**。第三者ホストへのスキャンは範囲外、という理由を添えた `❓` ノードとして表示します。全体図が必要なら管理会社／ISPへ。

アクティブな機器探索（`devices.py --scan`）も **自分の /24 サブネット限定** です。

---

## 動作環境

- Python 3.6+（標準ライブラリのみ）
- macOS（`traceroute` `ping` `arp` `route` `ipconfig` `scutil` `dns-sd` を使用）
- 世界地図（`geomap.py`）とIPジオロケーションはインターネット接続が必要。ジオAPIへ送るのは **公開IPのみ** で、内部IPは送信しません。

---

## クイックスタート

```bash
git clone https://github.com/claude-code-lab/where-does-my-packet-go
cd where-does-my-packet-go

make all     # すべての可視化を web/ に生成
make open    # ダッシュボード（web/index.html）を開く（全マップをタブで切替）
```

各ツールを個別に実行することもできます（下記）。

---

## 構成

```
scripts/   5本の測定スクリプト
web/       index.html（ダッシュボード本体）＋ 生成されたHTML（gitignore）
Makefile   生成・起動コマンド
```

## 5つのツール

| ツール | 出力 | 内容 |
|--------|------|------|
| `scripts/netmap.py` | `web/network-map.html` | 経路レイヤー図: このマシン → LAN → 上流 → ISP → 宛先。`-q` でホップ別 **ロス/ジッター**。 |
| `scripts/geomap.py` | `web/world-map.html` | 経路を **世界地図**（Leaflet）にプロット。宛先ごとに線を描画。 |
| `scripts/devices.py` | `web/devices-map.html` | 宅内LANの **機器一覧** ＋スター図。`-s` で自分の /24 をスイープし mDNS 情報も付与。 |
| `scripts/diagnose.py` | `web/report.html` | **自動診断**: 二重NAT、NATタイプ、ポート開放可否、パスMTU、DNSリゾルバ、IPv6。 |
| `scripts/monitor.py` | `web/timeline.html` | **継続監視**: スナップショットを記録し、経路変化・遅延スパイク・公開IP変化・新規機器を検知。 |
| `web/index.html` | — | 上記すべてをタブでまとめるダッシュボード。 |

### 例

```bash
python3 scripts/netmap.py --quality 8.8.8.8 github.com   # ロス/ジッター付き経路図
python3 scripts/geomap.py 1.1.1.1 youtube.com            # 指定宛先の世界地図
python3 scripts/devices.py --scan                        # LAN全数スイープ＋機器名
python3 scripts/diagnose.py                              # 診断レポート
python3 scripts/monitor.py                               # 監視スナップショットを1点追記
```

### 継続監視

`monitor.py` は実行ごとに `history.jsonl` へ1点追記し、`timeline.html` を再生成します。
スケジューラと組み合わせて監視を継続できます。Claude Code なら例えば:

```
/loop 5m python3 scripts/monitor.py        # 5分ごと
```

---

## ホップの分類

| レイヤー | 意味 | 区分 |
|----------|------|------|
| このマシン | 自分のPC | ✅ 管理下 |
| 宅内LAN | 自分のサブネット（`192.168.x.x`） | ✅ 管理下 |
| 上流・共用 | サブネット外のプライベートホップ（例: 建物NAT） | ⚠️ 管理外 |
| ISP CGNAT | キャリアグレードNAT（`100.64/10`） | ⚠️ 管理外 |
| ISP / 経由網 | 公開の経由ホップ | ⚠️ 管理外 |
| 宛先 | ターゲットサーバー | — |
| ❓ 非可視 | 応答しないホップ／第三者領域 | 🚫 非スキャン |

---

*Made with [Claude Code](https://claude.ai/code) (Claude Opus 4.8)*

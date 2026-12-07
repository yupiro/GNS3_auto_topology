# Junos CCC リング構成 検証ネットワーク 構成図

- **対象トポロジー**: [`junos_ccc_ring_topology.yml`](../examples/junos_ccc_ring_topology.yml)
- **版数**: 1.1（P1 によるMPLSコア冗長経路を追加）
- **ステータス**: **GNS3実機検証済み**（2026-12-07。CCC Up、VLAN10疎通、リンク断・疑似回線断・コア主経路断の障害試験とも合格。
  [検証報告](./junos-ccc-ring-verification-report.md)）
- **PowerPoint版**: [`junos-ccc-ring-design.pptx`](./junos-ccc-ring-design.pptx)（構成図は図形で作成しており編集可）
- **一枚絵**: [`junos-ccc-ring-overview.pptx`](./junos-ccc-ring-overview.pptx) / [`junos-ccc-ring-overview.png`](./junos-ccc-ring-overview.png)

![Junos CCC リング構成図（一枚絵）](./junos-ccc-ring-overview.png)

Junos（vJunos-router）2台の間をMPLS/LDP上のCCC疑似回線（`ethernet-ccc` + `l2circuit`）で
結び、IOU L2スイッチ3台のリングの1区間として利用する構成。スイッチから見るとCCC区間は
「SW1とSW2を直結する1本のケーブル」となり、Rapid PVST+がリング全体のループを防ぐ。
PE1-PE2間のMPLSコアは、直結リンク（主経路）に加えて P1 経由の冗長経路を持つ。

## 目次

1. [物理構成図](#1-物理構成図)
2. [論理構成図](#2-論理構成図)
3. [機器一覧](#3-機器一覧)
4. [インターフェース・アドレス一覧](#4-インターフェースアドレス一覧)
5. [障害時の経路切替](#5-障害時の経路切替)
6. [Junos初期コンフィグ](#6-junos初期コンフィグ)

## 1. 物理構成図

GNS3上のケーブル接続そのもの。各リンクには両端のインターフェース名と、トポロジーYAMLの
`links:` で使う `adapter/port` 番号を併記する。

```mermaid
flowchart TB
    SW3["SW3<br/>Cisco_L2SW (IOU L2)"]
    SW1["SW1<br/>Cisco_L2SW (IOU L2)"]
    SW2["SW2<br/>Cisco_L2SW (IOU L2)"]
    PE1["PE1<br/>vJunos-router 23.2R1.15"]
    PE2["PE2<br/>vJunos-router 23.2R1.15"]
    P1["P1<br/>vJunos-router 23.2R1.15"]

    SW1 ---|"Ethernet1/0 (1/0) ― Ethernet0/0 (0/0)"| SW3
    SW3 ---|"Ethernet1/0 (1/0) ― Ethernet1/0 (1/0)"| SW2
    SW1 ---|"Ethernet0/0 (0/0) ― ge-0/0/0 (1/0)"| PE1
    PE1 ===|"ge-0/0/1 (2/0) ― ge-0/0/1 (2/0)"| PE2
    PE2 ---|"ge-0/0/0 (1/0) ― Ethernet0/0 (0/0)"| SW2
    PE1 ---|"ge-0/0/2 (3/0) ― ge-0/0/0 (1/0)"| P1
    P1 ---|"ge-0/0/1 (2/0) ― ge-0/0/2 (3/0)"| PE2
```

| # | 端点A | 端点B | 用途 |
|---|---|---|---|
| 1 | SW1 Ethernet1/0 (`SW1:1/0`) | SW3 Ethernet0/0 (`SW3:0/0`) | スイッチリング（VLAN10トランク） |
| 2 | SW3 Ethernet1/0 (`SW3:1/0`) | SW2 Ethernet1/0 (`SW2:1/0`) | スイッチリング（VLAN10トランク） |
| 3 | SW1 Ethernet0/0 (`SW1:0/0`) | PE1 ge-0/0/0 (`PE1:1/0`) | CCCアクセス（スイッチ側はトランク） |
| 4 | PE1 ge-0/0/1 (`PE1:2/0`) | PE2 ge-0/0/1 (`PE2:2/0`) | MPLSコア（OSPF/LDP） |
| 5 | PE2 ge-0/0/0 (`PE2:1/0`) | SW2 Ethernet0/0 (`SW2:0/0`) | CCCアクセス（スイッチ側はトランク） |
| 6 | PE1 ge-0/0/2 (`PE1:3/0`) | P1 ge-0/0/0 (`P1:1/0`) | MPLSコア冗長経路 |
| 7 | P1 ge-0/0/1 (`P1:2/0`) | PE2 ge-0/0/2 (`PE2:3/0`) | MPLSコア冗長経路 |

> vJunos-router は adapter0 = fxp0（管理用、未接続）、adapter1 = ge-0/0/0、adapter2 = ge-0/0/1、adapter3 = ge-0/0/2。
> IOU L2 は adapter A / port P = EthernetA/P（`1/0` = Ethernet1/0）。リング用ポートは Ethernet1/0、PE向けは Ethernet0/0。

## 2. 論理構成図

### 2.1 L2（VLAN10 / STP）

CCC区間はL2完全透過のため、スイッチ3台は1つのL2三角リングを構成する。STPルートはSW3、
平常時はSW2 Ethernet0/0（CCC区間側）がAlternate（ブロッキング）となる。

```mermaid
flowchart TB
    SW3["SW3 ★STPルート<br/>priority 4096<br/>Vlan10: 192.168.10.3/24"]
    SW1["SW1<br/>priority 8192<br/>Vlan10: 192.168.10.1/24"]
    SW2["SW2<br/>priority 32768<br/>Vlan10: 192.168.10.2/24"]

    SW3 ---|"Ethernet0/0 Desg ― Ethernet1/0 Root"| SW1
    SW3 ---|"Ethernet1/0 Desg ― Ethernet1/0 Root"| SW2
    SW1 -.-|"Ethernet0/0 Desg ― Ethernet0/0 ✕Altn(BLK)<br/>CCC疑似回線 (PE1⇔PE2, vc-id 100)"| SW2
```

### 2.2 L3 / MPLS（PE間コア）

PE1・PE2・P1 はOSPF area 0でLoopbackを広告し、LDPでラベルを配布する。l2circuitはLoopback
間のターゲットLDPセッションで疑似回線ラベルを交換し、ge-0/0/0.0同士をクロスコネクトする。

OSPF metric は直結 10、P1 経由 100 + 100 = 200 とし、平常時は直結を使う。コア全リンクで BFD
（1000ms × 3）を動かし、直結の断を約3秒で検知して P1 経由に切り替える。l2circuit は Loopback 間で
張っているため、経路が切り替わっても疑似回線は張り直されない。

```mermaid
flowchart LR
    subgraph PE1["PE1 (lo0: 1.1.1.1/32)"]
        P1A["ge-0/0/0.0<br/>family ccc"]
        P1C["ge-0/0/1.0<br/>10.0.12.1/30<br/>family inet / mpls"]
        P1B["ge-0/0/2.0<br/>10.0.13.1/30"]
    end
    subgraph PE2["PE2 (lo0: 2.2.2.2/32)"]
        P2C["ge-0/0/1.0<br/>10.0.12.2/30<br/>family inet / mpls"]
        P2A["ge-0/0/0.0<br/>family ccc"]
        P2B["ge-0/0/2.0<br/>10.0.23.1/30"]
    end
    subgraph P1["P1 (lo0: 3.3.3.3/32)"]
        P1X["ge-0/0/0.0<br/>10.0.13.2/30"]
        P1Y["ge-0/0/1.0<br/>10.0.23.2/30"]
    end

    SW1(["SW1 Ethernet0/0"]) --- P1A
    P1C ===|"主経路: OSPF metric 10 / BFD / LDP<br/>10.0.12.0/30"| P2C
    P1B -.-|"冗長: metric 100"| P1X
    P1Y -.-|"冗長: metric 100"| P2B
    P2A --- SW2(["SW2 Ethernet0/0"])
    P1A -. "l2circuit neighbor 2.2.2.2<br/>virtual-circuit-id 100" .- P2A
```

## 3. 機器一覧

| 機器名 | 役割 | テンプレート役割名 → 実テンプレート | 設定投入 |
|---|---|---|---|
| `PE1` | CCC/l2circuit終端（SW1収容） | `junos-router` → `vJunos-router-23.2R1.15` | 手動（QEMU） |
| `PE2` | CCC/l2circuit終端（SW2収容） | `junos-router` → `vJunos-router-23.2R1.15` | 手動（QEMU） |
| `P1` | MPLSコア冗長経路の中継（LDP のみ。l2circuit は持たない） | `junos-router` → `vJunos-router-23.2R1.15` | 手動（QEMU） |
| `SW1` | リングスイッチ（CCC区間側designated） | `switch` → `Cisco_L2SW`（IOU） | 自動（gns3lab deploy） |
| `SW2` | リングスイッチ（平常時CCC区間をブロック） | `switch` → `Cisco_L2SW`（IOU） | 自動（gns3lab deploy） |
| `SW3` | リングスイッチ（STPルート） | `switch` → `Cisco_L2SW`（IOU） | 自動（gns3lab deploy） |

## 4. インターフェース・アドレス一覧

| 機器 | インターフェース | 設定 | 対向 |
|---|---|---|---|
| PE1 | ge-0/0/0 | `encapsulation ethernet-ccc`, `family ccc`, MTU 1600 | SW1 Ethernet0/0 |
| PE1 | ge-0/0/1 | 10.0.12.1/30, `family mpls`, MTU 9192, OSPF metric 10 | PE2 ge-0/0/1 |
| PE1 | ge-0/0/2 | 10.0.13.1/30, `family mpls`, MTU 9192, OSPF metric 100 | P1 ge-0/0/0 |
| PE1 | lo0.0 | 1.1.1.1/32（router-id / LDP / l2circuit） | — |
| PE2 | ge-0/0/0 | `encapsulation ethernet-ccc`, `family ccc`, MTU 1600 | SW2 Ethernet0/0 |
| PE2 | ge-0/0/1 | 10.0.12.2/30, `family mpls`, MTU 9192, OSPF metric 10 | PE1 ge-0/0/1 |
| PE2 | ge-0/0/2 | 10.0.23.1/30, `family mpls`, MTU 9192, OSPF metric 100 | P1 ge-0/0/1 |
| PE2 | lo0.0 | 2.2.2.2/32（router-id / LDP / l2circuit） | — |
| P1 | ge-0/0/0 | 10.0.13.2/30, `family mpls`, MTU 9192, OSPF metric 100 | PE1 ge-0/0/2 |
| P1 | ge-0/0/1 | 10.0.23.2/30, `family mpls`, MTU 9192, OSPF metric 100 | PE2 ge-0/0/2 |
| P1 | lo0.0 | 3.3.3.3/32（router-id / LDP） | — |
| SW1 | Ethernet0/0 / Ethernet1/0 | dot1qトランク（allowed vlan 10） | PE1 / SW3 |
| SW1 | Vlan10 | 192.168.10.1/24 | — |
| SW2 | Ethernet0/0 / Ethernet1/0 | dot1qトランク（allowed vlan 10） | PE2 / SW3 |
| SW2 | Vlan10 | 192.168.10.2/24 | — |
| SW3 | Ethernet0/0 / Ethernet1/0 | dot1qトランク（allowed vlan 10） | SW1 / SW2 |
| SW3 | Vlan10 | 192.168.10.3/24 | — |

## 5. 障害時の経路切替

| 状態 | SW2 Ethernet0/0（CCC側） | SW3 → SW2 の経路 |
|---|---|---|
| 平常時 | Alternate（BLK） | SW3 Ethernet1/0 → SW2 Ethernet1/0（直結） |
| SW2-SW3間リンク断 | Root（FWD）へ遷移 | SW3 → SW1 → PE1 =CCC= PE2 → SW2 |
| CCC疑似回線断（PE1で `deactivate protocols l2circuit`） | ダウン（リングが開く） | SW3 → SW2（直結、影響なし） |

MPLSコアの経路（CCC区間を通る通信の、PE1 ⇔ PE2 間の経路）:

| 状態 | PE1 → 2.2.2.2 の LSP | 疑似回線 | 切替時間の目安 |
|---|---|---|---|
| 平常時 | ge-0/0/1（直結、metric 10） | Up | — |
| PE1-PE2 直結リンク断 | ge-0/0/2 → P1 → PE2（metric 200） | Up のまま | 約2〜3秒（BFD 検知 3秒以内。試験Cで ping ロス 2回） |
| 直結リンク復旧 | ge-0/0/1 に自動で戻る | Up のまま | ロスなし |

確認コマンド:

- PE1/PE2: `show ldp session` / `show l2circuit connections` / `show route table inet.3`（LSP の経路）
- PE1/PE2/P1: `show ospf neighbor` / `show bfd session`
- SW1: `show cdp neighbors`（Ethernet0/0の先にSW2が見えればCCC区間はL2透過）
- SW2: `show spanning-tree vlan 10`

## 6. Junos初期コンフィグ

PE1/PE2/P1の初期コンフィグ（階層形式）を以下に置いている。トポロジーYAMLの `config:`（`set` 形式）
と同じ内容に、ログインユーザー・SSH・syslog・タイムゾーン・LLDPを加えたもの。

- [`examples/configs/junos_ccc_ring/PE1.conf`](../examples/configs/junos_ccc_ring/PE1.conf)
- [`examples/configs/junos_ccc_ring/PE2.conf`](../examples/configs/junos_ccc_ring/PE2.conf)
- [`examples/configs/junos_ccc_ring/P1.conf`](../examples/configs/junos_ccc_ring/P1.conf)

| 項目 | 設定値 |
|---|---|
| root パスワード | `Juniper123`（検証用。SHA-512ハッシュで格納） |
| ログインユーザー | `lab` / `Juniper123`（class super-user） |
| SSH | 有効（root-login deny） |
| タイムゾーン | Asia/Tokyo |

投入手順（GNS3コンソール）:

```text
login: root            # 初回はパスワード無し
root@:~ # cli
root> configure
root# load merge terminal
  (PE1.conf / PE2.conf の内容を貼り付け → Ctrl+D)
root# show | compare   # 差分確認
root# commit
```

> vJunos は初期状態で `chassis auto-image-upgrade` が有効で、fxp0 の DHCP メッセージがコンソールに出続ける。
> `delete chassis auto-image-upgrade` → `commit` で止まる（YAML の `config:` には含めてある）。
>
> Junosは `system root-authentication` が無いと最初の `commit` が
> `Missing mandatory statement: 'root-authentication'` で失敗する。初期コンフィグと
> YAMLの `config:` の両方に含めてある。

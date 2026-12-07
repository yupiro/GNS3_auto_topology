# Junos CCC リング構成 検証報告

- **報告日**: 2026-12-07
- **対象トポロジー**: [`examples/junos_ccc_ring_topology.yml`](../examples/junos_ccc_ring_topology.yml)（`junos_ccc_ring_lab`）
- **構成図**: [`junos-ccc-ring-design.md`](./junos-ccc-ring-design.md) / [一枚絵](./junos-ccc-ring-overview.png)
- **検証環境**: GNS3サーバー `10.13.3.65`。PE1/PE2/P1 = vJunos-router 23.2R1.15、SW1〜SW3 = Cisco IOU L2（テンプレート `Cisco_L2SW`）
- **ログ**: [`logs/junos-ccc-ring/2026-12-07/`](./logs/junos-ccc-ring/2026-12-07/)

## 1. 結論

| No | 項目 | 結果 |
|---|---|---|
| 1 | CCC疑似回線（l2circuit vc-id 100）が PE1・PE2 とも Up | ✅ 合格 |
| 2 | CCC区間がL2透過（SW1 Et0/0 の CDP ネイバーに SW2 が見える） | ✅ 合格 |
| 3 | 平常時のSTP（ルート SW3、SW2 Et0/0 が Altn BLK） | ✅ 合格 |
| 4 | SW1/SW2/SW3 間の VLAN10 疎通 | ✅ 合格（全方向 100%） |
| 5 | 試験A: SW2-SW3間リンク断で CCC 経由に迂回 | ✅ 合格（連続ping 60/60、ロス 0） |
| 6 | 試験B: 疑似回線断でも通信継続 | ✅ 合格（連続ping 60/60、ロス 0） |
| 7 | 各試験からの復旧 | ✅ 合格（ロス 0、STP・疑似回線とも元の状態に戻る） |
| 8 | 追加: P1 によるMPLSコア冗長経路（OSPF/BFD/LDP が3台で確立、平常時は直結を使用） | ✅ 合格 |
| 9 | 試験C: コア主経路（PE1-PE2）断で P1 経由に迂回、疑似回線は Up のまま | ✅ 合格（連続ping 60回中ロス 2回 ≒ 約2〜3秒） |
| 10 | 試験C からの復旧（直結へ自動で戻る） | ✅ 合格（ロス 0） |

構成図どおりに動作することを確認した。No.8〜10 は P1 追加後の検証で、[7章](#7-追加検証-mplsコア冗長経路p1追加) に記載する。ただし初回投入時には、CCC が Up しない不具合が
あった。原因と対処は [2章](#2-初回投入時の不具合と対処) に記載する。

## 2. 初回投入時の不具合と対処

### 2.1 CCC が Up しない：PE1 の OSPF ネットワークタイプ不一致

| | PE1 | PE2 |
|---|---|---|
| `ospf area 0 interface ge-0/0/1.0` | broadcast（`interface-type p2p` が欠落） | p2p |

ネイバーは Full になるが、片側が broadcast・片側が p2p のため LSA の整合が取れず、
相手の lo0 への経路がインストールされなかった。l2circuit は lo0 間の LDP セッションで
ラベルを交換するため、疑似回線が Up しない。

- **対処**: PE1 に `set protocols ospf area 0.0.0.0 interface ge-0/0/1.0 interface-type p2p` を投入
- **結果**: commit 直後に 2.2.2.2/32 が OSPF・LDP で学習され、l2circuit が Up（08:40:01 UTC）

### 2.2 リング用ポートが実際の配線と不一致

トポロジーは当初 IOSvL2（GigabitEthernet0/N）を前提に作成していたが、このサーバーの
`Cisco_L2SW` は IOU で、`links:` の `1/0` は **Ethernet1/0** に対応する。スイッチの設定は
リング用ポートを Ethernet0/1 として投入されていたため、SW間リンクで VLAN10 が通っていなかった。

- **対処**: SW1/SW2/SW3 の Ethernet1/0 を VLAN10 トランクに設定し、Ethernet0/1 を初期化。
  トポロジーYAML・設計書・PowerPoint もEthernet0/0（PE向け）/ Ethernet1/0（リング用）に修正
- **ログ**: [`00_fix-push_switches.log`](./logs/junos-ccc-ring/2026-12-07/00_fix-push_switches.log)
  （冒頭の `Translating "end"` は exec モードで `end` を送ったことによるもので、影響なし）

### 2.3 コンソールへの貼り付けで行が欠ける

GNS3 コンソールへ複数行をまとめて貼り付けた際、次の行が欠けたり末尾が切れたりした。

- PE1: `set protocols mpls interface ge-0/0/1.0`（→ `L2CIRCUIT:MPLS must be enabled` エラー）
- PE2: `virtual-circuit-id 100`（→ `Missing mandatory statement: 'virtual-circuit-id'`）
- PE1: `interface-type p2p`（→ 2.1 の原因）
- SW3: Ethernet0/0 の `switchport mode trunk`

**再発防止**: Junos は `load set terminal` で読み込ませる。修正投入と試験は、プロンプトを
確認しながら1行ずつ送るスクリプト（[`scripts/`](./logs/junos-ccc-ring/2026-12-07/scripts/)）で実施した。

## 3. 試験方法

- 各ノードのコンソール（telnet）にスクリプトで接続し、コマンドと出力を時刻付きで記録した。
- 連続pingは IOS の `ping <宛先> repeat 1 timeout 1` を1秒ごとに実行し、1回ずつ成否を記録した。
  1秒未満の瞬断は検出できない。
- 各試験とも「事前状態 → 連続ping開始 → 10秒後に障害発生 → 計60秒 → 障害中の状態 →
  連続ping開始 → 10秒後に復旧 → 計60秒 → 復旧後の状態」の順で実施した。
- 時刻はログのヘッダーと ping のタイムラインが実施PCの時刻（JST）、Junos の出力（Time last up、
  commit 時刻）が機器の時刻（UTC）。JST = UTC + 9時間。

## 4. 試験A: SW2-SW3間リンク断（SW2 Ethernet1/0 shutdown）

ログ: [`testA_sw2-sw3-link-failure.log`](./logs/junos-ccc-ring/2026-12-07/testA_sw2-sw3-link-failure.log)、
[`testA_ping_SW3-to-SW2.log`](./logs/junos-ccc-ring/2026-12-07/testA_ping_SW3-to-SW2.log)、
[`testA_ping_SW3-to-SW2_restore.log`](./logs/junos-ccc-ring/2026-12-07/testA_ping_SW3-to-SW2_restore.log)

| 確認項目 | 事前 | 障害中 | 復旧後 |
|---|---|---|---|
| SW2 Et0/0（CCC側） | Altn BLK | **Root FWD** | Altn BLK |
| SW2 Et1/0（SW3側） | Root FWD | shutdown | Root FWD |
| SW2 の CDP ネイバー | — | Eth0/0 の先に **SW1**（CCC 経由） | — |
| PE1 ge-0/0/0 Input / Output packets | 2165 / 294 | 2250 / 367（+85 / +73） | — |
| SW3 → SW2 連続ping | — | 60/60（ロス 0） | 60/60（ロス 0） |

障害中は SW3 → SW1 → PE1 =CCC= PE2 → SW2 の経路に切り替わり、PE1 の CCC ポートの
カウンタも ping の分だけ増えている。RSTP で Alternate ポートがそのまま Root ポートに
昇格するため、1秒単位の ping ではロスは観測されなかった。

## 5. 試験B: CCC疑似回線断（PE1 deactivate protocols l2circuit）

ログ: [`testB_pseudowire-down.log`](./logs/junos-ccc-ring/2026-12-07/testB_pseudowire-down.log)、
[`testB_ping_SW1-to-SW2.log`](./logs/junos-ccc-ring/2026-12-07/testB_ping_SW1-to-SW2.log)、
[`testB_ping_SW1-to-SW2_restore.log`](./logs/junos-ccc-ring/2026-12-07/testB_ping_SW1-to-SW2_restore.log)

| 確認項目 | 事前 | 疑似回線断中 | 復旧後 |
|---|---|---|---|
| PE2 l2circuit 状態 | Up | **OL**（no outgoing label） | Up（08:57:17 UTC） |
| SW2 Et0/0（CCC側） | Altn BLK | Desg FWD（※） | Altn BLK |
| SW1 → SW2 連続ping | — | 60/60（ロス 0） | 60/60（ロス 0） |

※ 疑似回線が切れても SW と PE 間のリンク自体は Up のままなので、SW1・SW2 とも Et0/0 で
BPDU を受け取れなくなり、両側が Designated（FWD）になる。フレームは PE で捨てられるため
ループにはならない。なお疑似回線断中も SW1 の CDP に SW2 が表示されているが、これは
保持時間（180秒）内の古いエントリである（Holdtme が 128 まで減っている）。

平常時の SW1 → SW2 の通信は SW3 経由なので、疑似回線が切れても影響はない。復旧時も、
SW2 Et0/0 が Altn BLK に戻るまでの間にロスは観測されなかった。

## 6. 試験A・B後の状態

ログ: [`final-state.log`](./logs/junos-ccc-ring/2026-12-07/final-state.log)

- PE1/PE2: OSPF Full、LDP Operational、l2circuit Up。両側とも `interface-type p2p`
- SW1 Et0/0 の CDP ネイバーに SW2（CCC 区間の L2 透過）
- STP: ルート SW3、SW2 Et0/0 が Altn BLK（平常時の状態に戻っている）

## 7. 追加検証: MPLSコア冗長経路（P1追加）

PE1-PE2 間の直結リンク（MPLSコア）に対する冗長経路として、vJunos-router を1台（P1）追加した。

### 7.1 設計

```
 PE1 ge-0/0/1 ==== 10.0.12.0/30 (metric 10) ==== PE2 ge-0/0/1     主経路
 PE1 ge-0/0/2 -- 10.0.13.0/30 -- P1 -- 10.0.23.0/30 -- PE2 ge-0/0/2   冗長経路 (metric 100 + 100)
                                 lo0 3.3.3.3
```

| 項目 | 内容 |
|---|---|
| 経路選択 | OSPF metric で直結（10）を優先し、P1 経由（200）は直結断のときだけ使う |
| ラベル | P1 でも MPLS/LDP を動かし、迂回用のラベルを平常時から受け取っておく（Junos LDP は liberal retention） |
| 障害検知 | コア全リンクで BFD（1000ms × 3、検知 3秒）。BFD 無しだと OSPF dead-interval（40秒）まで迂回しない |
| 疑似回線 | l2circuit は lo0 間（1.1.1.1 ⇔ 2.2.2.2）なので設定変更なし。下位の LSP が P1 経由に切り替わるだけ |

設定は [`examples/junos_ccc_ring_topology.yml`](../examples/junos_ccc_ring_topology.yml) の `config:` と
[`examples/configs/junos_ccc_ring/`](../examples/configs/junos_ccc_ring/) の PE1/PE2/P1.conf。
GNS3 上のノード名 `vJunos-router-23.2R1.15-1` は API で `P1` に変更した。

### 7.2 投入と状態確認

ログ: [`10_core-redundancy_push.log`](./logs/junos-ccc-ring/2026-12-07/10_core-redundancy_push.log)、
[`11_core-redundancy_verify.log`](./logs/junos-ccc-ring/2026-12-07/11_core-redundancy_verify.log)

- P1 は YAML の `config:` を全行、PE1/PE2 は全行を再 `set` で投入。PE1/PE2 の差分は ge-0/0/2、OSPF metric/BFD、
  mpls/ldp の対象インターフェース追加と、ge-0/0/0 の description 修正（旧名 Gi0/0）のみ。各ノードで
  `show | compare` → `commit check` → `commit` の順に実施。
- P1 の初回投入は、`show | compare` の出力行末の `## SECRET-DATA` をスクリプトがプロンプトと誤判定して
  commit check の結果を読めず、commit せずに rollback した（スクリプトを修正して再投入。機器への影響なし）。
  あわせて fxp0 の DHCP メッセージがコンソールに割り込むため、`delete chassis auto-image-upgrade` を P1/PE1/PE2 の
  `config:` に追加した。
- 投入中も疑似回線は Up のまま（`# Up trans` 1 のまま）。

| 確認項目 | PE1 | PE2 | P1 |
|---|---|---|---|
| OSPF ネイバー | PE2・P1 とも Full | PE1・P1 とも Full | PE1・PE2 とも Full |
| BFD | 2セッション Up（検知 3.000秒） | 同左 | 同左 |
| LDP セッション | 2.2.2.2・3.3.3.3 Operational | 1.1.1.1・3.3.3.3 Operational | 1.1.1.1・2.2.2.2 Operational |
| 対向PE lo0 への経路 | 2.2.2.2 via ge-0/0/1（metric 10） | 1.1.1.1 via ge-0/0/1（metric 10） | — |
| l2circuit | Up | Up | — |

### 7.3 試験C: コア主経路断（PE1-PE2 間リンクを GNS3 で suspend）

ログ: [`testC_core-primary-link-failure.log`](./logs/junos-ccc-ring/2026-12-07/testC_core-primary-link-failure.log)、
[`testC_ping_SW3-to-SW2.log`](./logs/junos-ccc-ring/2026-12-07/testC_ping_SW3-to-SW2.log)、
[`testC_ping_SW3-to-SW2_restore.log`](./logs/junos-ccc-ring/2026-12-07/testC_ping_SW3-to-SW2_restore.log)

平常時は CCC 区間に通信が流れないため、まず SW2 Ethernet1/0 を shutdown して SW3 → SW2 の通信を CCC 経由に
寄せてから、PE1-PE2 間リンクを GNS3 API で suspend した。suspend はパケットを捨てるが両端のリンクは Up のまま
なので、伝送路途中での断に相当し、BFD で検知される。

| 確認項目 | 事前 | 主経路断中 | 復旧後 |
|---|---|---|---|
| PE1 → 2.2.2.2 の LSP（inet.3） | ge-0/0/1（直結） | **ge-0/0/2 → P1（Push 299792）** | ge-0/0/1（直結に自動で戻る） |
| PE1 の OSPF / BFD | PE2・P1 とも Up | P1 のみ Up | PE2・P1 とも Up |
| P1 の OSPF | — | PE1・PE2 とも Full | — |
| l2circuit（PE1・PE2） | Up（Up trans 1） | **Up（Up trans 1）** | Up（Up trans 1） |
| SW2 Et0/0（CCC側） | Root FWD | Root FWD（変化なし） | Root FWD → 試験後 Altn BLK |
| SW3 → SW2 連続ping | — | 60回中ロス **2回**（22:13:08, 22:13:09） | 60/60（ロス 0） |

- 主経路断から約2〜3秒（BFD の検知時間 3秒以内）で P1 経由に切り替わった。疑似回線は一度も Down せず、
  STP も動かなかったため、スイッチ側から見た影響はこの数秒のロスだけである。
- 復旧時は直結の OSPF/BFD が再確立した後、LSP が直結に戻った（metric による切り戻し）。ロスは観測されなかった。
- PE1 ge-0/0/2 のパケットカウンタも増えている（329/311 → 506/510）が、この値には BFD・OSPF・LDP の制御パケットが
  含まれる。迂回の根拠は inet.3 の経路（P1 のラベル 299792 を Push）とする。
- 試験後に SW2 Ethernet1/0 を no shutdown し、SW2 Et0/0 が Altn BLK に戻ったことを確認した（C-7）。

ロスをさらに減らすには、BFD の間隔を短くする（例: 300ms × 3）、または LDP の LFA / RSVP の FRR を使う方法がある。
GNS3 上の仮想ルーターでは短い BFD 間隔が不安定になりやすいため、今回は 1000ms × 3 とした。

## 8. ログ一覧

| ファイル | 内容 |
|---|---|
| `00_fix-push_switches.log` | SW1〜SW3 への修正コンフィグ投入（2.2） |
| `testA_sw2-sw3-link-failure.log` | 試験A のコマンドと出力（全ノード、時刻付き） |
| `testA_ping_SW3-to-SW2.log` / `..._restore.log` | 試験A の連続pingタイムライン（障害時 / 復旧時） |
| `testB_pseudowire-down.log` | 試験B のコマンドと出力（全ノード、時刻付き） |
| `testB_ping_SW1-to-SW2.log` / `..._restore.log` | 試験B の連続pingタイムライン（障害時 / 復旧時） |
| `final-state.log` | 試験A・B後の全ノードの状態 |
| `10_core-redundancy_push.log` | P1/PE1/PE2 へのコア冗長化設定の投入（7.2） |
| `11_core-redundancy_verify.log` | 投入後の OSPF / BFD / LDP / 経路 / l2circuit の確認 |
| `testC_core-primary-link-failure.log` | 試験C のコマンドと出力（全ノード、時刻付き） |
| `testC_ping_SW3-to-SW2.log` / `..._restore.log` | 試験C の連続pingタイムライン（障害時 / 復旧時） |
| `scripts/push_fix.py` | 修正コンフィグ投入スクリプト |
| `scripts/push_core.py` | コア冗長化設定の投入スクリプト（YAML の `config:` を1行ずつ投入、commit check 後に commit） |
| `scripts/failover_test.py` | 障害試験スクリプト（`python failover_test.py <ログ出力先> [A] [B] [V] [C]`。C はリポジトリ直下で実行） |

## 9. 未実施事項

- 1秒未満の瞬断の計測（ping 間隔の制約による）
- P1 側リンク（PE1-P1 / P1-PE2）の断（平常時は使っていない経路のため、通信への影響はない想定）
- 主経路・冗長経路の同時断（疑似回線断＝試験B と同じ結果になる想定）
- P1 自体の再起動

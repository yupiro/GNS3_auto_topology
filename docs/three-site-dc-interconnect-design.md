# 中規模データセンター3拠点間接続ネットワーク 基本設計書

- **対象トポロジー**: [`three_site_dc_interconnect_topology.yml`](../examples/three_site_dc_interconnect_topology.yml)
- **版数**: 1.2（監視サーバー`MON-TYO`追加 + GNS3実機で検証・修正）
- **ステータス**: GNS3実機（`vm` compute）でdeploy・検証済み。IPsec/BGP/OSPF/EIGRP/SNMP監視の
  疎通を実機で確認し、検証中に見つかった問題は本書・トポロジーYAML双方に反映済み
  （[11.5章](#115-実機検証で見つかった問題)参照）
- **使用機器**: ネットワーク機器はすべてCisco製品（IOSv / IOSvL2）で構成。配線のみを表す
  Ethernet switchノード（`WAN_Core`）と、監視サーバー`MON-TYO`（Zabbix Appliance）を除き、
  プロトコルを話すノードはCisco機器で統一している。

東京DC（TYO）・大阪DC（OSA）・名古屋DC（NGY）の3拠点を、OSPF・EIGRP・static route・
再配布・BGP・IPsec・STPを組み合わせて相互接続する中規模データセンター間WANを設計する。

## 目次

1. [システム概要](#1-システム概要)
2. [ネットワーク全体構成](#2-ネットワーク全体構成)
3. [機器一覧・役割](#3-機器一覧役割)
4. [拠点間接続方式(WAN)](#4-拠点間接続方式wan)
5. [拠点内ルーティング設計](#5-拠点内ルーティング設計)
6. [相互再配布とループ防止](#6-相互再配布とループ防止)
7. [拠点内L2冗長化(STP)設計](#7-拠点内l2冗長化stp設計)
8. [セキュリティ方針(IPsec)](#8-セキュリティ方針ipsec)
9. [IPアドレス計画](#9-ipアドレス計画)
10. [検証手順](#10-検証手順)
11. [監視(SNMP/Zabbix)設計](#11-監視snmpzabbix設計)
    - [11.5 実機検証で見つかった問題](#115-実機検証で見つかった問題)
12. [前提条件・制約事項](#12-前提条件制約事項)

## 1. システム概要

### 1.1 目的

東京DC・大阪DC・名古屋DCという運用時期・機種選定の異なる3つのデータセンターを、単一のWAN
基盤上で相互接続する。各DCは既存のIGP資産（OSPF/EIGRP/static route）をそのまま活かしつつ、
拠点間はインターネット/広域網経由のIPsec保護トンネル + BGPで疎結合に統合する、という
実務でよくある「M&Aやリージョン追加で異なるIGPドメインが混在するDC間接続」を模したシナリオ。

- 🔒 **暗号化**: 拠点間の全トラフィックをIPsec（IKEv1 + ESP、GRE over IPsec）で保護
- 🌐 **疎結合な拠点間統合**: 拠点間はBGPのみを流し、各拠点のIGP（OSPF/EIGRP）はBGPの背後に
  隠蔽する。拠点ごとにIGPの種類やプロセスを変えても拠点間接続方式に影響しない
- 🔁 **再配布によるドメイン間経路交換**: 境界ルーターでIGP⇔BGPを相互再配布し、route-mapの
  タグ付けでBGP経由の経路をIGPへ再配布した後にBGPへ再度巻き戻さない（再配布ループ防止）
- 🗂️ **拠点内の経路管理方針の使い分け**: 名古屋DCのレガシーセグメントはOSPFの動的広告対象
  から意図的に外し、static route + `redistribute static` で明示管理する
- 🌲 **L2アクセス層の冗長化**: 各拠点のアクセス層はL2スイッチ2台を二重リンクで接続し、
  STP（Rapid PVST+）でループを防止しつつ冗長性を確保する

### 1.2 適用範囲

東京DC・大阪DC・名古屋DCの境界ルーター（`TYO-RTR` / `OSA-RTR` / `NGY-RTR`）、各拠点の
アクセス層L2スイッチ、名古屋DCのレガシーセグメント用アクセスルーター（`ACCESS-RT-NGY`）、
および各拠点のWeb/DBセグメントを対象とする。WAN側の物理媒体（実際のインターネット/MPLS等の
選定）は本書のスコープ外とし、共有Ethernetセグメント（`WAN_Core`）として抽象化する。

## 2. ネットワーク全体構成

3拠点の境界ルーターは共有WANセグメント（`WAN_Core`）上でIPsec保護されたGREトンネルを
フルメッシュ（3本）で確立し、トンネル区間でeBGPをフルメッシュに張る。各拠点内はBGPの
背後で独立したIGPドメイン（東京=OSPF、大阪=EIGRP、名古屋=OSPF別プロセス）として運用する。

```mermaid
flowchart TB
    subgraph TYO["東京DC (AS 65001, OSPF area0)"]
        TRTR[TYO-RTR]
        TSWA[SW-TYO-A] --- TSWB[SW-TYO-B]
        TSWA -.->|"STPで1本blocking"| TSWB
        TRTR --- TSWA
        TSWA --- WT[Web-TYO]
        TSWB --- DT[DB-TYO]
        TSWB --- MON[MON-TYO<br>Zabbix]
    end

    subgraph WAN["WAN_Core (共有セグメント)"]
        CORE((WAN_Core))
    end

    subgraph OSA["大阪DC (AS 65002, EIGRP 100)"]
        ORTR[OSA-RTR]
        OSWA[SW-OSA-A] --- OSWB[SW-OSA-B]
        OSWA -.->|"STPで1本blocking"| OSWB
        ORTR --- OSWA
        OSWA --- WO[Web-OSA]
        OSWB --- DO[DB-OSA]
    end

    subgraph NGY["名古屋DC (AS 65003, OSPF area0 別プロセス)"]
        NRTR[NGY-RTR]
        NSWA[SW-NGY-A] --- NSWB[SW-NGY-B]
        NSWA -.->|"STPで1本blocking"| NSWB
        NRTR --- NSWA
        NSWA --- WN[Web-NGY]
        NSWB --- DN[DB-NGY]
        NRTR --- ARTN[ACCESS-RT-NGY]
        ARTN -->|"static route"| LN[Legacy-NGY]
    end

    TRTR == "IPsec+GRE / Tunnel12" ==> CORE == "IPsec+GRE / Tunnel12" ==> ORTR
    ORTR == "IPsec+GRE / Tunnel23" ==> CORE == "IPsec+GRE / Tunnel23" ==> NRTR
    NRTR == "IPsec+GRE / Tunnel13" ==> CORE == "IPsec+GRE / Tunnel13" ==> TRTR

    MON -.->|"SNMP v2c poll"| TRTR
    MON -.->|"SNMP v2c poll\n(IGP<->BGP再配布経路経由)"| ORTR
    MON -.->|"SNMP v2c poll\n(IGP<->BGP再配布経路経由)"| NRTR
    MON -.->|"SNMP v2c poll"| TSWA
    MON -.->|"SNMP v2c poll"| TSWB
```

## 3. 機器一覧・役割

| 機器名 | 役割 | 機種（テンプレート） | 設置拠点 |
|---|---|---|---|
| `TYO-RTR` | 東京DC境界ルーター（IPsec/GRE終端、OSPF⇔BGP再配布） | Cisco IOSv 15.9(3)M12 | 東京DC |
| `OSA-RTR` | 大阪DC境界ルーター（IPsec/GRE終端、EIGRP⇔BGP再配布） | Cisco IOSv 15.9(3)M12 | 大阪DC |
| `NGY-RTR` | 名古屋DC境界ルーター（IPsec/GRE終端、OSPF⇔BGP再配布、static⇒OSPF再配布） | Cisco IOSv 15.9(3)M12 | 名古屋DC |
| `ACCESS-RT-NGY` | 名古屋DCレガシーセグメント収容ルーター | Cisco IOSv 15.9(3)M12 | 名古屋DC |
| `SW-*-A` / `SW-*-B`（各拠点2台） | アクセス層L2スイッチ（STP、二重リンクの冗長ループ） | Cisco IOSvL2 | 各拠点 |
| `WAN_Core` | 拠点間共有セグメント（IPsec対向点、配線のみ） | Ethernet switch | — |
| `Web-*` / `DB-*` | 各拠点のWeb/DB代表端末 | VPCS | 各拠点 |
| `Legacy-NGY` | 名古屋DCのレガシーサーバー（static routeで到達性確保） | VPCS | 名古屋DC |
| `MON-TYO` | 監視サーバー（SNMP v2cで全RTR/全L2スイッチをポーリング） | Zabbix Appliance（QEMU） | 東京DC |

## 4. 拠点間接続方式(WAN)

3拠点間はIPsec（IKEv1、トランスポートモード）で保護したGREトンネルをフルメッシュで3本
確立し、各トンネル上でeBGPピアリングを行う。

| レイヤ | 方式 | 説明 |
|---|---|---|
| 暗号化 | IPsec（IKEv1、トランスポートモード） | 境界ルーター間のGREパケットをESPで保護。拠点ペアごとに個別の事前共有鍵を設定 |
| トンネリング | GRE（Tunnel12/Tunnel23/Tunnel13） | 境界ルーター間フルメッシュ、各/30サブネット |
| 経路制御(WAN) | eBGPフルメッシュ（TYO=AS65001, OSA=AS65002, NGY=AS65003） | 拠点ごとに異なるASを割り当て、拠点内IGPの違いをBGPで吸収する |

拠点内IGPが東京DC・名古屋DCで同じOSPFであっても、プロセスが独立している（OSPFネイバー
関係を直接結ばない）ため、拠点間の到達性は必ずBGP経由となる。これにより、将来的に
拠点のIGPを変更（例: 名古屋DCをEIGRPへ移行）してもWAN側の設計に影響しない。

## 5. 拠点内ルーティング設計

| 拠点 | IGP | 備考 |
|---|---|---|
| 東京DC | OSPF（プロセス1、area 0） | Loopback0 + LANセグメント(10.1.1.0/24)を収容 |
| 大阪DC | EIGRP（AS 100） | Loopback0 + LANセグメント(10.2.1.0/24)を収容 |
| 名古屋DC | OSPF（プロセス1、area 0。東京とは独立ドメイン） | LANセグメント(10.3.1.0/24)に加え、レガシーセグメントをstatic routeで収容 |

名古屋DCのレガシーセグメント（`10.3.10.0/24`）は`ACCESS-RT-NGY`配下にあり、`NGY-RTR`の
OSPFネットワーク文には含めない。`NGY-RTR`に`ip route 10.3.10.0 255.255.255.0 10.3.9.2`を
設定し、`redistribute static subnets`でOSPFへ外部経路（O E2）として再配布することで、
名古屋DC内の他セグメントおよび他拠点からも到達可能にする。

## 6. 相互再配布とループ防止

各境界ルーターはIGPとBGPの両方を話す唯一のノードであり、双方向の再配布が必要になる。
単純に双方向再配布すると「IGP→BGP→(対向拠点)→IGPへ再配布 →再度BGPへ再配布」という
再配布ループが発生し得るため、route-mapによるタグ管理でループを防止する。

| 再配布方向 | 設定 | ループ防止策 |
|---|---|---|
| BGP → IGP | `redistribute bgp <AS> ... route-map TAG-FROM-BGP` | `TAG-FROM-BGP`でタグ`100`を付与してIGPへ注入 |
| IGP → BGP | `redistribute {ospf\|eigrp} ... route-map BLOCK-BGP-TAG` | `BLOCK-BGP-TAG`でタグ`100`の経路（=BGP由来）を`deny`し、自拠点純正の経路のみBGPへ再配布 |

名古屋DCのみ、OSPF→BGPの再配布で外部経路（レガシーセグメントのO E2）も含める必要があるため
`redistribute ospf 1 match internal external 1 external 2 route-map BLOCK-BGP-TAG`とし、
内部経路に加えE1/E2経路もBGPへ再配布対象にしている。

```mermaid
flowchart LR
    BGP[("BGP\n(拠点間)")] -- "redistribute bgp\n+ set tag 100" --> IGP[("拠点内IGP\nOSPF/EIGRP")]
    IGP -- "redistribute ospf/eigrp\n(tag 100はdeny)" --> BGP
```

## 7. 拠点内L2冗長化(STP)設計

各拠点のアクセス層は、境界ルーターの下に2台のL2スイッチ（`SW-*-A` / `SW-*-B`）を配置し、
2本のリンクで接続することで意図的にL2ループを作る。Rapid PVST+によりループを検知・防止し、
片方のスイッチ・片方のポートがblocking状態になることでブロードキャストストームを回避する。

| 項目 | 設定 | 狙い |
|---|---|---|
| STPモード | `spanning-tree mode rapid-pvst`（全スイッチ） | 高速収束なRapid PVST+を明示的に使用 |
| ルートブリッジ固定 | `SW-*-A`に`spanning-tree vlan 1 priority 4096` | ルートブリッジをA側に固定し、`SW-*-B`側の冗長ポートが一貫してblockingになるようにする |
| 冗長リンク | `SW-*-A` ⇔ `SW-*-B` 間を2本のリンクで接続 | 片方が故障してももう片方へ自動的にフェイルオーバーする |

境界ルーターは`SW-*-A`側にのみ接続し、Web端末を`SW-*-A`側、DB端末を`SW-*-B`側に接続する
ことで、境界ルーター⇔DB端末間の通信が必ずスイッチ間リンクを経由する構成にし、STPの
ブロッキング/フォワーディング挙動を実際のトラフィックで確認できるようにしている。

## 8. セキュリティ方針(IPsec)

| 項目 | 設定値 |
|---|---|
| 鍵交換（IKEv1） | `AES-256` / `SHA-256` / DHグループ`14` / 事前共有鍵（拠点ペアごとに個別） |
| データ保護（IPsec） | `ESP AES-256` + `HMAC-SHA256`、トランスポートモード |
| 保護対象 | Tunnel12/Tunnel23/Tunnel13（GRE）を通過する拠点間IP通信全て（BGP制御パケットを含む） |
| 事前共有鍵の管理 | 拠点ペアごとに異なる鍵を使用（`VpnTyoOsa2026` / `VpnOsaNgy2026` / `VpnTyoNgy2026`）し、1拠点の鍵漏洩が他拠点間トンネルに波及しないようにする |

## 9. IPアドレス計画

| セグメント | サブネット | 備考 |
|---|---|---|
| Loopback0（router-id） | TYO=1.1.1.1/32, OSA=2.2.2.2/32, NGY=3.3.3.3/32 | OSPF router-id / BGP router-id |
| WAN共有セグメント | 172.16.0.0/24 | TYO-RTR=.1, OSA-RTR=.2, NGY-RTR=.3 |
| Tunnel12（TYO⇔OSA） | 172.31.12.0/30 | TYO=.1, OSA=.2 |
| Tunnel23（OSA⇔NGY） | 172.31.23.0/30 | OSA=.1, NGY=.2 |
| Tunnel13（TYO⇔NGY） | 172.31.13.0/30 | TYO=.1, NGY=.2 |
| 東京DC LAN | 10.1.1.0/24 | TYO-RTR=.1, Web-TYO=.10, DB-TYO=.11 |
| 大阪DC LAN | 10.2.1.0/24 | OSA-RTR=.1, Web-OSA=.10, DB-OSA=.11 |
| 名古屋DC LAN | 10.3.1.0/24 | NGY-RTR=.1, Web-NGY=.10, DB-NGY=.11 |
| 名古屋DC トランジット | 10.3.9.0/30 | NGY-RTR=.1, ACCESS-RT-NGY=.2 |
| 名古屋DC レガシー | 10.3.10.0/24 | ACCESS-RT-NGY=.1, Legacy-NGY=.10（static route収容） |
| 東京DC LAN（監視サーバー） | 10.1.1.0/24 | MON-TYO=.20（Zabbix Appliance） |
| 各拠点L2スイッチ mgmt SVI（Vlan1） | 各拠点LANサブネット内 | SW-TYO-A/B=10.1.1.91/.92, SW-OSA-A/B=10.2.1.91/.92, SW-NGY-A/B=10.3.1.91/.92 |

## 10. 検証手順

1. 各境界ルーターで`show crypto isakmp sa`/`show crypto ipsec sa` → 各トンネルでIPsec SAが
   確立していること（TYO-RTRなら対OSA・対NGYの2本）
2. 各境界ルーターで`show ip bgp summary` → 他拠点2つとのBGPネイバーがEstablishedであること
3. `TYO-RTR`で`show ip route` → 10.2.1.0/24（大阪LAN）・10.3.1.0/24（名古屋LAN）がBGP経由で
   見えること。また各拠点内では`show ip ospf database external`等でO E2として学習されること
4. `NGY-RTR`で`show ip route static` → 10.3.10.0/24（レガシー）がstaticで見え、
   `show ip ospf database external`にO E2として現れていること
5. `Web-TYO` → `Web-OSA`へping → OSPF(東京)→BGP→EIGRP(大阪)の相互再配布による疎通確認
6. `Web-TYO` → `Legacy-NGY`（10.3.10.10）へping →
   OSPF(東京)→BGP→OSPF(名古屋、static再配布分)の疎通確認
7. `SW-TYO-B`で`show spanning-tree vlan 1` → `SW-TYO-A`への2本のリンクのうち片方がFWD、
   もう片方がBLK（alternate）になっていること（他拠点のスイッチペアも同様）
8. BLKポート側のリンクを一旦切断してもFWD側だけでWeb-DB間のpingが継続すること
   （ループ防止と冗長化の両立確認）
9. `MON-TYO`から`snmpwalk -v2c -c SnmpRoZbx2026 <対象IP> system` が全RTR（Lo0アドレス）・
   全スイッチSVI（Vlan1）に対して応答すること（詳細は[11章](#11-監視snmpzabbix設計)参照）

## 11. 監視(SNMP/Zabbix)設計

### 11.1 構成

東京DC LAN（`10.1.1.0/24`）に監視サーバー`MON-TYO`（Zabbix Appliance）を配置し、SNMP v2c
（Read-Only）で全拠点のRTR/L2スイッチをポーリングする。監視対象・監視主体を明確にするため
拠点をまたぐ監視トラフィックも既存のIGP⇔BGP相互再配布経路（[6章](#6-相互再配布とループ防止)）
にそのまま相乗りさせ、監視専用の経路や拠点間トンネルは追加しない。

| 項目 | 設定値 |
|---|---|
| 設置場所 | 東京DC LAN（`SW-TYO-B`配下、`10.1.1.20/24`、GW `10.1.1.1`） |
| SNMPバージョン | v2c（コミュニティベース、Read-Only） |
| コミュニティ文字列 | `SnmpRoZbx2026`（全監視対象ノード共通） |
| アクセス制御 | 番号付き標準ACL `90`（`permit host 10.1.1.20`のみ）を`snmp-server community`に適用し、MON-TYO以外からのSNMP読み出しを拒否 |
| 監視対象 | `TYO-RTR`/`OSA-RTR`/`NGY-RTR`（Loopback0）、`ACCESS-RT-NGY`（`10.3.10.1`、レガシーセグメント側）、`SW-*-A`/`SW-*-B`（mgmt SVI `Vlan1`） |

### 11.2 スイッチ側のmgmt SVI追加

`SW-*-A`/`SW-*-B`（Cisco IOSvL2）は元々L2専用でIPアドレスを持たないため、SNMPで応答させる
ために各拠点LANサブネット内に`interface Vlan1`のmanagement SVIを追加した。L2スイッチには
`ip routing`を有効化していないため、自サブネット外（監視サーバー宛）への応答には経路が要る。

設計時点では`ip default-gateway`（自拠点境界ルーターのLAN側IP）で解決する想定だったが、
実機検証の結果このテンプレートでは`ip default-gateway`が効かないことが判明した
（[11.5章](#115-実機検証で見つかった問題)参照）ため、静的デフォルトルート
（`ip route 0.0.0.0 0.0.0.0 <RTR>`）に変更している。

| ノード | mgmt SVI (Vlan1) | 静的デフォルトルート |
|---|---|---|
| `SW-TYO-A` / `SW-TYO-B` | 10.1.1.91 / 10.1.1.92 | `ip route 0.0.0.0 0.0.0.0 10.1.1.1`（`TYO-RTR`） |
| `SW-OSA-A` / `SW-OSA-B` | 10.2.1.91 / 10.2.1.92 | `ip route 0.0.0.0 0.0.0.0 10.2.1.1`（`OSA-RTR`） |
| `SW-NGY-A` / `SW-NGY-B` | 10.3.1.91 / 10.3.1.92 | `ip route 0.0.0.0 0.0.0.0 10.3.1.1`（`NGY-RTR`） |

大阪DC/名古屋DCのLAN（`10.2.1.0/24`/`10.3.1.0/24`）は元々IGP⇔BGP相互再配布で東京DC LANと
相互到達可能（[検証手順5](#10-検証手順)で確認済み）のため、mgmt SVIを追加するだけで
MON-TYOからのSNMPポーリングが届く。監視のために新規の再配布・ルーティング設定は不要。

### 11.3 ACCESS-RT-NGYのデフォルトルート追加

`ACCESS-RT-NGY`は既存設計ではLAN側（`10.3.10.0/24`）とNGY-RTR方向（`10.3.9.0/30`）の
直接接続経路しか持たず、それ以外の宛先（例: MON-TYOの`10.1.1.20`）への戻り経路が無かった。
監視サーバーからのSNMPポーリングに応答できるよう`ip route 0.0.0.0 0.0.0.0 10.3.9.1`
（`NGY-RTR`方向のデフォルトルート）を追加した。これにより監視だけでなく、[検証手順6](#10-検証手順)
（`Web-TYO` → `Legacy-NGY`のping）で必要な復路も併せて確保される。

### 11.4 Zabbix側の運用

- ノード導入手順（GNS3へのアプライアンス登録、初回起動時のネットワーク設定投入）は
  [zabbix-monitoring-guide.md](./zabbix-monitoring-guide.md)を参照。
- `gns3lab deploy`/`configure`のCLI自動投入はLinux VM（Zabbix Appliance）には非対応のため、
  MON-TYOのIPアドレス設定はGNS3コンソールから、Zabbix側のホスト登録・テンプレート割り当ては
  Web UI（`https://10.1.1.20`）から、それぞれ手動で行う。
- ラボ用途のためSNMP v2c（コミュニティベース）を採用しているが、実運用ではSNMPv3
  （認証・暗号化あり）への置き換えを推奨する。
- ホストPCのブラウザから直接Web UIを開きたい場合（任意）は、`MON-TYO`に2枚目のNICを
  追加しGNS3 VMの実NICへCloudノード（`HostAccess`）でブリッジする構成が使える。
  環境依存のため`gns3lab deploy`では完結せず、deploy後に追加の手動設定が必要。
  手順・実機で踏んだ落とし穴は[zabbix-monitoring-guide.md 10章](./zabbix-monitoring-guide.md#10-ホストpcからweb-uiに直接アクセスする任意)を参照。
- 監視対象10台へ公式テンプレート「Cisco IOS by SNMP」を紐付けると、ICMP ping疎通・
  CPU/メモリ使用率・全インターフェースのトラフィック/状態・障害トリガー(1ホストあたり
  数十件)がまとめて有効になる。実機でリンクダウン→アラート発火→復旧→自動解消まで
  確認済み。手順・注意点は[zabbix-monitoring-guide.md 12章](./zabbix-monitoring-guide.md#12-公式テンプレートの紐付けicmp-ping障害トリガー等)を参照。
- Zabbix Web UIの`Monitoring > Maps`にトポロジーマップ（拠点構成をそのまま反映、障害時は
  アイコンが自動着色）も登録可能。手順は[zabbix-monitoring-guide.md 11章](./zabbix-monitoring-guide.md#11-トポロジーマップの登録任意)を参照。

### 11.5 実機検証で見つかった問題

`three_site_dc_interconnect_topology.yml`を実際にGNS3（`vm` compute）へdeployし、`MON-TYO`から
全拠点のRTR/L2スイッチをSNMPポーリングできることを確認した（IOSv/IOSvL2への設定は
`gns3lab.console`の`_push_ios_config`をtelnet経由で流用して10台へ投入。`MON-TYO`から
Zabbix API経由でSNMPポーリングを行い、`TYO-RTR`/`OSA-RTR`/`NGY-RTR`/`ACCESS-RT-NGY`/
`SW-TYO-A`の5台で実際に`sysDescr`値取得に成功、詳細は
[zabbix-monitoring-guide.md 9章](./zabbix-monitoring-guide.md#9-実機検証結果2026-08)を参照）。
検証中に以下3件の実機特有の問題が見つかり、本書・トポロジーYAMLとも修正済み。

| # | 問題 | 症状 | 対処 |
|---|---|---|---|
| 1 | `iosvl2-switch`で`ip default-gateway`が効かない | `show ip route`の「Gateway of last resort」が`not set`のまま。自拠点RTRへのpingは通るが、他拠点からのSNMPポーリングには応答しない | `ip route 0.0.0.0 0.0.0.0 <RTR>`（静的デフォルトルート）に置き換え（[11.2章](#112-スイッチ側のmgmt-svi追加)） |
| 2 | 名古屋レガシーセグメント（`10.3.10.0/24`）がBGPへ再配布されない | `NGY-RTR`の`show ip bgp`に載らず、他拠点から不通（`ACCESS-RT-NGY`への監視ポーリングも失敗） | `NGY-RTR`のRIB上では`10.3.10.0/24`の最良経路がstatic自体のため`redistribute ospf`の対象に入らない。`router bgp 65003`に`redistribute static`を追加 |
| 3 | `ACCESS-RT-NGY`の監視ポーリング先IP | `10.3.9.2`（NGY-RTRとの点間リンク）はどのIGP/BGPにも広告されず恒久的に他拠点から不通 | 監視ポーリング先を`10.3.10.1`（レガシーセグメント側、問題2の修正で到達可能）に変更 |

いずれもトポロジーYAMLの設定・コメントに反映済み。#2は監視機能とは独立した既存設計側の
バグで、[検証手順6](#10-検証手順)（`Web-TYO` → `Legacy-NGY`のping）の復路が本来から成立して
いなかったことも今回判明した（`ACCESS-RT-NGY`への`ip route 0.0.0.0 0.0.0.0 10.3.9.1`追加と
合わせて成立するようになった）。

## 12. 前提条件・制約事項

- 本設計はGNS3上のシミュレーション環境（Cisco IOSv / IOSvL2）を前提としたトポロジー定義。
  監視サーバー追加を機にGNS3実機（`vm` compute）上で実際にdeploy・検証済み
  （[11.5章](#115-実機検証で見つかった問題)参照）。
- `iosvl2-switch`は本トポロジーで新規に導入した役割名。GNS3サーバー側にCisco IOSvL2相当の
  L2スイッチイメージが登録されていることを前提とする（[README.mdのテンプレート対応表](../README.md)参照）。
- IOSv/IOSvL2はQEMU系ノードのため、`gns3lab`によるCLI自動投入は非対応。境界ルーター・
  アクセスルーター・L2スイッチへの設定はGNS3コンソールから手動投入する運用を前提とする
  （Web/DB/LegacyのVPCSは自動投入対応）。
- WAN側の物理媒体は共有Ethernetセグメント（`WAN_Core`）として抽象化しており、実際の
  インターネット/MPLS等の帯域・遅延特性は本設計の対象外とする。
- 拠点間はGREトンネルのフルメッシュ（3本）のみで、各トンネルは単一経路（バックアップ回線
  なし）。トンネル自体の冗長化が必要な場合は[`wan_gre_mpls_redundancy.yml`](../examples/wan_gre_mpls_redundancy.yml)
  の設計を参照。
- `MON-TYO`（Zabbix Appliance）はGNS3公式カタログに標準搭載されていないため、利用者側で
  アプライアンスの入手・登録が必要（[zabbix-monitoring-guide.md](./zabbix-monitoring-guide.md)参照）。
  role名`zabbix-server`は`gns3lab_templates.yml.example`に例を記載しており、実テンプレート名
  は環境ごとに`gns3lab_templates.yml`側で対応付ける（本リポジトリの検証環境では
  `Zabbix Appliance 7.4.13`として実際に取り込み・登録済み）。監視サーバー自体もCLI自動投入非対応の
  Linux VMのため、`config:`は定義していない（IPアドレス設定はGNS3コンソールから手動投入）。

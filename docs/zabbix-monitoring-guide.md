# Zabbix Appliance 監視サーバー 導入ガイド

GNS3ラボに監視サーバーを組み込む際の標準構成として、[Zabbix公式配布のAppliance（OVA）](https://www.zabbix.com/download_appliance)
をQEMUノードとしてGNS3に取り込む手順をまとめる。[three_site_dc_interconnect_topology.yml](../examples/three_site_dc_interconnect_topology.yml)
の`MON-TYO`ノードはこの手順で用意したアプライアンスを前提としている（設計の詳細は
[three-site-dc-interconnect-design.md 11章](./three-site-dc-interconnect-design.md#11-監視snmpzabbix設計)を参照）。

無料の常設アプライアンスをまとめた[free-appliances-guide.md](./free-appliances-guide.md)とは異なり、
Zabbixは本リポジトリのGNS3環境に**未導入**の前提で書いている。他のトポロジーに監視サーバーを
組み込みたい場合も、このガイドの1〜3は共通して使い回せる。

## 目次

1. [概要](#1-概要)
2. [入手・GNS3への登録](#2-入手gns3への登録)
3. [初回起動・ネットワーク設定](#3-初回起動ネットワーク設定)
4. [Web UIへのログインと初期設定](#4-web-uiへのログインと初期設定)
5. [SNMPホストの登録（監視対象の追加）](#5-snmpホストの登録監視対象の追加)
6. [監視対象ルーター/スイッチ側の前提設定](#6-監視対象ルータースイッチ側の前提設定)
7. [config: 自動投入の対応状況](#7-config-自動投入の対応状況)
8. [注意点・トラブルシューティング](#8-注意点トラブルシューティング)
9. [実機検証結果(2026-08)](#9-実機検証結果2026-08)
10. [ホストPCからWeb UIに直接アクセスする(任意)](#10-ホストpcからweb-uiに直接アクセスする任意)
11. [トポロジーマップの登録(任意)](#11-トポロジーマップの登録任意)
12. [公式テンプレートの紐付け(ICMP ping・障害トリガー等)](#12-公式テンプレートの紐付けicmp-ping障害トリガー等)
13. [グローバルスクリプト(Ping/Traceroute/Detect OS)](#13-グローバルスクリプトpingtraceroutedetect-os)

## 1. 概要

| 項目 | 内容 |
|---|---|
| 実体 | Zabbix Appliance（Zabbix公式のOVA、内部はAlma Linuxベース + Zabbix server/frontend/agent一式） |
| 役割名の例（本リポジトリ） | `zabbix-server`（[gns3lab_templates.yml.example](../gns3lab_templates.yml.example)参照） |
| ライセンス | Zabbix本体はGPLv2の無料OSS。Applianceイメージ自体も無料配布 |
| 監視方式 | SNMP（v1/v2c/v3）、Zabbix Agent、IPMI、Webシナリオなど。ネットワーク機器の監視は基本SNMP |
| 推奨リソース | 2GB RAM以上 / vCPU 2（ラボ規模の監視台数なら1GBでも動作するが起動が遅くなる） |

## 2. 入手・GNS3への登録

1. [Zabbix公式サイトのAppliance配布ページ](https://www.zabbix.com/download_appliance)から、
   最新の安定版（LTS推奨）の **QCOW2** または **OVA** 形式イメージをダウンロードする。
   GNS3はQEMUベースなのでQCOW2が最も手間が少ない（OVAの場合は展開してvmdk/qcow2を取り出す）。
2. GNS3 GUIの `Edit > Preferences > QEMU > QEMU VMs` から `New` でVMテンプレートを新規作成し、
   ダウンロードしたディスクイメージを指定する（他の無料アプライアンス群と同じ手順。詳細は
   [free-appliances-guide.md](./free-appliances-guide.md)のいずれかの機種の登録例を参考にする）。
   - RAM: 2048MB以上、CPU: 2、ネットワークアダプタ: `e1000`または`virtio-net-pci`を1つ（`eth0`のみで足りる）
   - コンソールタイプ: `telnet`（他の無料アプライアンスと統一）
3. テンプレート名を控え、`gns3lab_templates.yml`に役割名（例: `zabbix-server`）で登録する。

```yaml
# gns3lab_templates.yml
templates:
  zabbix-server: "Zabbix Appliance 7.4.13"   # 実テンプレート名は登録時に付けた名前に合わせる
```

本リポジトリの環境では上記の手順で実際に `Zabbix Appliance 7.4.13`（`vm` compute、QEMU、
`adapters: 1` / `ram: 2048MB` / `cpus: 2`）を取り込み済み。`gns3lab templates` で確認できる。

## 3. 初回起動・ネットワーク設定

Zabbix Applianceはデフォルトで`eth0`がDHCPクライアントとして起動する。GNS3ラボ内には通常
DHCPサーバーが無いため、初回起動後にコンソール（telnet）から手動で固定IPを設定する。
起動完了まではDHCP要求がタイムアウトするのを待つ関係で**5分前後かかる**（`A start job is
running for LSB: Bring up/down networking` が延々と表示されるが正常）。ログインプロンプトは
`appliance login:`（バージョン7.4.13時点、Rocky Linux 8.10ベース）。

Zabbix Appliance 7.4.13の実機では **NetworkManagerが無効・`nmcli`コマンド自体が未インストール**
だった。ネットワーク設定はRHEL系の伝統的な`ifcfg`ファイル（`network`サービス）で行う。

```
# ログイン (初期: root / zabbix)
appliance login: root
Password: zabbix

# /etc/sysconfig/network-scripts/ifcfg-eth0 を書き換え
[root@appliance ~]# cat > /etc/sysconfig/network-scripts/ifcfg-eth0 << 'EOF'
DEVICE=eth0
BOOTPROTO=none
ONBOOT=yes
TYPE=Ethernet
NM_CONTROLLED=no
IPADDR=10.1.1.20
NETMASK=255.255.255.0
GATEWAY=10.1.1.1
DEFROUTE=yes
EOF
[root@appliance ~]# systemctl restart network
[root@appliance ~]# ip -br addr show eth0
```

`three_site_dc_interconnect_topology.yml`の`MON-TYO`であれば `10.1.1.20/24`, GW `10.1.1.1` を設定する。
（`nmtui`/`nmcli`が使える版のApplianceであればそちらでも同様に設定できる。バージョンにより
ネットワーク管理方式が異なりうるため、まず`which nmcli`で確認するとよい。）

## 4. Web UIへのログインと初期設定

1. ブラウザで `http://<MON-TYOのIP>/` （バージョンによっては初回のみセットアップウィザードが
   表示される）にアクセスする。
2. 初期ログイン: `Admin` / `zabbix`（**初回ログイン後に必ずパスワードを変更する**）。
3. ログイン後、`Data collection > Host groups` に監視対象のグループ（例: `TYO-DC` / `OSA-DC` / `NGY-DC`）
   を作成しておくと、後続のホスト登録が整理しやすい。

## 5. SNMPホストの登録（監視対象の追加）

`Data collection > Hosts > Create host` から、監視対象ノードごとにホストを1つずつ登録する。

| 項目 | 設定例（`TYO-RTR`の場合） |
|---|---|
| Host name | `TYO-RTR` |
| Host groups | `TYO-DC` |
| Interfaces | SNMP、IP: `1.1.1.1`（Loopback0）、Port: `161` |
| Templates | `Cisco IOS by SNMP`（Zabbix公式テンプレート。IOSvL2スイッチには`Generic SNMP`系や`Cisco Catalyst`系テンプレートを利用） |

SNMP interfaceの詳細設定（歯車アイコン）で以下を指定する。

| 項目 | 値 |
|---|---|
| SNMP version | SNMPv2 |
| SNMP community | `SnmpRoZbx2026`（`three_site_dc_interconnect_topology.yml`の設定例に合わせる） |

登録後、ホスト一覧の `ZBX`/`SNMP` アイコンが緑になれば疎通・認証ともに成功している。
灰色/赤の場合は[8章](#8-注意点トラブルシューティング)を参照。

`three_site_dc_interconnect_topology.yml`を使う場合の登録対象一覧:

| ホスト名 | SNMPポーリング先IP |
|---|---|
| TYO-RTR | 1.1.1.1 |
| OSA-RTR | 2.2.2.2 |
| NGY-RTR | 3.3.3.3 |
| ACCESS-RT-NGY | 10.3.10.1（レガシーセグメント側。`10.3.9.2`は他拠点から未到達のため使わない） |
| SW-TYO-A / SW-TYO-B | 10.1.1.91 / 10.1.1.92 |
| SW-OSA-A / SW-OSA-B | 10.2.1.91 / 10.2.1.92 |
| SW-NGY-A / SW-NGY-B | 10.3.1.91 / 10.3.1.92 |

## 6. 監視対象ルーター/スイッチ側の前提設定

Zabbixからポーリングできるようにするには、監視対象側にもSNMPの受け口が必要。IOSv/IOSvL2の
最小設定例（`three_site_dc_interconnect_topology.yml`の実装済み設定と同じ）:

```
access-list 90 permit host 10.1.1.20
snmp-server community SnmpRoZbx2026 RO 90
```

L2スイッチ（IOSvL2）はデフォルトでIPアドレスを持たないため、mgmt用のSVIを追加する必要がある
（[three-site-dc-interconnect-design.md 11.2章](./three-site-dc-interconnect-design.md#112-スイッチ側のmgmt-svi追加)参照）。

```
interface Vlan1
 ip address 10.1.1.91 255.255.255.0
 no shutdown
ip route 0.0.0.0 0.0.0.0 10.1.1.1
```

`ip default-gateway`ではなく静的デフォルトルート(`ip route 0.0.0.0 0.0.0.0 <RTR>`)を使うこと。
理由は[8章](#8-注意点トラブルシューティング)参照。

## 7. config: 自動投入の対応状況

Zabbix Applianceは汎用Linux VMであり、`gns3lab deploy`/`configure`の`config:`によるCLI自動投入
（[README参照](../README.md#2b-ノードに初期設定を持たせるconfig自動投入)）は**非対応**。
[3章](#3-初回起動ネットワーク設定)のネットワーク設定はGNS3コンソールから、
[5章](#5-snmpホストの登録監視対象の追加)のホスト登録はWeb UIから、それぞれ手動で行う。

## 8. 注意点・トラブルシューティング

- 初回起動はディスクの初期化・サービス起動（Zabbix server/frontend/DB）に加えてDHCP要求の
  タイムアウト待ちが入るため、ログインプロンプトが出るまで**5分前後**かかる（[3章](#3-初回起動ネットワーク設定)参照）。
- Zabbix Appliance 7.4.13の実機には`snmpwalk`/`snmpget`（net-snmp-utils）は入っておらず、
  `net-snmp-libs`（Zabbix serverが内部で使う共有ライブラリ）のみ導入済み。ラボ環境は
  インターネットに出られない構成が多く`yum install`もできないため、SNMP疎通の確認は
  スタンドアロンコマンドではなく**Zabbix自身のAPI**（`curl`で`127.0.0.1/api_jsonrpc.php`を叩く。
  `curl`は標準搭載）でホスト登録→ポーリング結果を見るのが最も確実（[9章](#9-実機検証結果2026-08)参照）。
- `iosvl2-switch`は`ip default-gateway`が機能しない（[6章](#6-監視対象ルータースイッチ側の前提設定)参照）。
  設定後は対象スイッチで`show ip route`の「Gateway of last resort」が設定されているか必ず確認すること。
- 名古屋DCのレガシーセグメントのように、拠点内でstatic routeとして持っているだけの経路は
  `redistribute ospf`/`redistribute eigrp`では拾われない（自ルーターのRIB上でstaticが
  最良経路のままだとOSPF/EIGRP由来として扱われないため）。`router bgp`側にも
  `redistribute static`を明示しないと他拠点から到達できない。
- SNMPステータスが赤/灰色の場合の確認順序:
  1. `MON-TYO`から対象IPへping（IP到達性そのものの確認。到達しない場合は上記の
     ルーティング関連の問題を疑う）
  2. 対象ノード側で`show access-lists 90`のhit countが増えているか（ACLで弾かれていないか）
  3. コミュニティ文字列のtypo（Zabbix側・機器側で完全一致しているか）
  4. UDP/161がGNS3上のリンク経路でブロックされていないか（クラウド/NATノードを経由する構成の場合）
- ラボ用途のためSNMP v2c（コミュニティ平文）を使っているが、本番相当の検証をしたい場合は
  SNMPv3（認証+暗号化）に切り替えることを推奨する。
- Zabbix Appliance自体のディスク容量はデフォルトで小さめに切られていることがあるため、
  監視対象・保持期間を増やす場合はQEMU VM設定でディスクサイズを拡張すること。

## 9. 実機検証結果(2026-08)

`three_site_dc_interconnect_topology.yml`を実際にGNS3(`vm` compute)へdeployし、`MON-TYO`から
全拠点のRTR/L2スイッチをSNMPポーリングできることを確認した。IOSv/IOSvL2への`config:`はCLI
自動投入非対応のため、`gns3lab.console`の`_push_ios_config`（enable→configure terminal→
貼り付け→write memory）を流用したtelnet自動投入で10台へ投入し、`MON-TYO`はコンソールから
[3章](#3-初回起動ネットワーク設定)の手順で固定IPを設定した。

- 検証方法: `MON-TYO`のシェルから`curl`でZabbix API（`user.login`→`hostgroup.create`→
  `host.create`（SNMPインターフェース付き）→`item.create`（type=20, `snmp_oid`指定）→
  ポーリング後に`item.get`）を叩き、[5章](#5-snmpホストの登録監視対象の追加)の登録対象一覧
  10台すべてで実際に`sysDescr`（OID `1.3.6.1.2.1.1.1.0`）の値取得に成功、
  `host.get`の`interfaces[].available`が`1`（利用可能）になることを確認した。
- 見つかった実機特有の問題（[6章](#6-監視対象ルータースイッチ側の前提設定)・[8章](#8-注意点トラブルシューティング)に反映済み）:
  1. `iosvl2-switch`では`ip default-gateway`が効かない → `ip route 0.0.0.0 0.0.0.0 <RTR>`に変更
  2. 名古屋DCのレガシーセグメント(`10.3.10.0/24`)がBGPへ再配布されず他拠点から不通
     → `NGY-RTR`の`router bgp 65003`に`redistribute static`を追加
  3. `ACCESS-RT-NGY`は`10.3.9.2`(NGY-RTRとの点間リンク)では恒久的に他拠点から不通のため、
     監視ポーリング先を`10.3.10.1`に変更
  4. Zabbix Appliance 7.4.13は`nmcli`未搭載・NetworkManager無効（[3章](#3-初回起動ネットワーク設定)参照）

## 10. ホストPCからWeb UIに直接アクセスする(任意)

MON-TYOの`10.1.1.0/24`はGNS3ラボ内の仮想セグメントであり、通常はGNS3サーバーが動く
ホストPCから直接到達できない（`gns3lab`が動いているPC自身から`ping 10.1.1.20`しても
届かない）。ブラウザでZabbix Web UIを直接開きたい場合は、MON-TYOに2枚目のNICを追加し、
GNS3 VMの実ネットワークインターフェースへ**Cloudノードでブリッジ**する構成を追加する。

`three_site_dc_interconnect_topology.yml`には`MON-TYO`の2番目のアダプタ(`adapter1`)と
`HostAccess`（Cloudノード、role名`cloud`）ノードの接続だけは定義済みだが、以下3点は
`gns3lab`が対応していない/環境依存のため、**deploy後に手動で行う必要がある**。

### 10.1 手順

1. **MON-TYOのアダプタ数を2に変更**（ノードは停止してから変更）

   ```
   PUT /v2/projects/{project_id}/nodes/{mon_tyo_node_id}
   {"properties": {"adapters": 2}}
   ```

2. **HostAccess(Cloudノード)をGNS3 VMの実NICにブリッジ**。ブリッジ先インターフェース名は
   環境によって異なる（`gns3lab_config.yml`のGNS3サーバーが動くマシン側で、ホストPCから
   到達できるアダプタ名を確認すること。本リポジトリの検証環境では`vm` computeの`eth0`が
   ホストPCのVMware host-onlyアダプタ(`VMnet1`, `192.168.80.0/24`)と同一セグメントだった）。

   ```
   GET /v2/computes/{compute_id}/network/interfaces   # インターフェース名を確認
   PUT /v2/projects/{project_id}/nodes/{hostaccess_node_id}
   {"properties": {"ports_mapping": [
       {"name": "eth0", "interface": "<実インターフェース名>", "port_number": 0, "type": "ethernet"}
   ]}}
   ```

3. **MON-TYOのeth1に、ブリッジ先セグメント内の未使用な静的IPを設定**（GNS3コンソールから。
   [3章](#3-初回起動ネットワーク設定)と同じ`ifcfg`方式）。

   ```
   cat > /etc/sysconfig/network-scripts/ifcfg-eth1 << 'EOF'
   DEVICE=eth1
   BOOTPROTO=none
   ONBOOT=yes
   TYPE=Ethernet
   NM_CONTROLLED=no
   IPADDR=192.168.80.200
   NETMASK=255.255.255.0
   EOF
   ifup eth1
   ```

   （デフォルトゲートウェイは設定不要。eth0側の`10.1.1.1`宛デフォルトルートはそのまま
   ラボ内トラフィック用に残る。同一セグメント内のホストPCへは直接到達できる）

4. ホストPCのブラウザで `http://<eth1に設定したIP>/` を開く。

### 10.2 実機で踏んだ落とし穴: QEMUノードのUDPトンネルポート不整合

**既にリンクで接続され起動中のQEMUノードに、後からアダプタを追加すると、既存リンクの
反対側ノードを再起動しない限りリンクが切れる。** GNS3のQEMUノードはリンクごとに固定の
UDPポートペア（`-netdev socket,udp=<相手の受信ポート>,localaddr=<自分の受信ポート>`）を
プロセス起動時のコマンドラインに焼き込む。片方のノード（例: MON-TYO）だけ停止→
`adapters`変更→起動、を行うと、そのノードの当該アダプタのUDPポートが再割り当てされるが、
**起動しっぱなしの反対側ノード（例: SW-TYO-B）のコマンドラインは変わらない**ため、
双方のポートが噛み合わなくなり、リンクが確立しない（新しい側は`ip link`上は`UP`でも
`link is not ready`、相手側の`show interfaces status`は`connected`のまま食い違う）。

**対処**: アダプタを追加した側のノードを起動した**後**に、リンクの反対側ノードも
一度`stop`→`start`する（または該当リンクを一度削除して張り直してから両ノードを起動する）。
両ノードが同じタイミングで（=お互い最新のポート情報を反映して）起動していれば正しく
ペアリングされる。

この問題は`config: `による自動投入や`gns3lab deploy`の通常フローでは発生しない
（全ノードを新規作成・同時起動するため）。既存の稼働中トポロジーに後からアダプタを
追加する場合にのみ踏む可能性がある。

## 11. トポロジーマップの登録(任意)

Zabbix Web UIの `Monitoring > Maps` に、実際のDCトポロジーを模したマップを登録できる。
GNS3のトポロジー図をそのまま取り込む機能は無いため、`map.create` APIで手動構築する
（Web UIのマップエディタから同じものをGUI操作で作ることも可能）。

### 11.1 前提: 残りのスイッチもSNMPホスト登録する

[5章](#5-snmpホストの登録監視対象の追加)の登録対象一覧のうち、`SW-TYO-A`以外の5台
（`SW-TYO-B`/`SW-OSA-A`/`SW-OSA-B`/`SW-NGY-A`/`SW-NGY-B`）が未登録の場合は、
`host.create`→`item.create`（[9章](#9-実機検証結果2026-08)の検証と同じ手順）で
先に登録しておく。全10台が揃っている前提でマップを組む。

### 11.2 map.create の構成

`selements`（マップ要素）と`links`（要素間の接続線）を1回の`map.create`呼び出しで作る。
`links`から要素を参照するための`selementid`は呼び出し側で仮の連番を振ってよく（実際の
IDには作成時に自動的に置き換わる）、host要素は`elements: [{"hostid": "..."}]`で対象ホストを
指定する。

| 用途 | `elementtype` | 備考 |
|---|---|---|
| ホストと連動するアイコン（RTR/SW） | `0`（host） | `elements`必須。障害があると自動で色が変わる |
| ホストと連動しない飾りアイコン（`WAN_Core`, `MON-TYO`自身） | `4`（image） | `elements`キー自体を省略する（空配列`[]`でもエラーになる） |

既定のアイコンセットのIDは`image.get`（`imagetype: 1`）で取得できる。本トポロジーでは
`Router_(64)`（RTR用）、`Switch_(64)`（スイッチ/`WAN_Core`用）、`Server_(64)`（`MON-TYO`用）
を使用した。

```json
{
  "jsonrpc": "2.0",
  "method": "map.create",
  "params": {
    "name": "Three-Site DC Interconnect",
    "width": 1000,
    "height": 700,
    "selements": [
      {"selementid": "1", "elementtype": 4, "iconid_off": "155", "x": 480, "y": 40, "label": "WAN_Core"},
      {"selementid": "2", "elementtype": 0, "iconid_off": "125", "x": 140, "y": 200, "elements": [{"hostid": "<TYO-RTRのhostid>"}]}
    ],
    "links": [
      {"selementid1": "1", "selementid2": "2"}
    ]
  },
  "id": 1
}
```

ペイロードが長くなるため、[10章](#10-ホストpcからweb-uiに直接アクセスする任意)と同様に
MON-TYOのコンソール上でJSONファイルへheredocで書き出し、`curl -d @ファイル名`で送信すると
telnet経由でも安定して投入できる（1行の巨大な`-d '...'`はコンソールの行折り返しで壊れやすい）。

### 11.3 レイアウト（本トポロジーの実例）

`WAN_Core`を最上部に置き、東京・大阪・名古屋の3クラスタを配置、実際のGNS3上の配線
（[topology.yml](../examples/three_site_dc_interconnect_topology.yml)の`links:`）と
一致させて11本の接続線を引いた。VPCS端末（Web/DB/Legacy-NGY）はSNMP監視対象外のため
マップには含めていない。

| 接続 | 内容 |
|---|---|
| `WAN_Core` - 各拠点RTR | 拠点間WAN（IPsec/GRE、実際はここにトンネルが通る） |
| 各拠点RTR - `SW-*-A` | 拠点アクセス層への接続 |
| `SW-*-A` - `SW-*-B` | アクセス層冗長リンク（STP、実際は2本あるが線は1本で表現） |
| `SW-TYO-B` - `MON-TYO` | 監視サーバー自身の接続点 |
| `NGY-RTR` - `ACCESS-RT-NGY` | 名古屋レガシーセグメント収容ルーター |

### 11.4 ハマった点

- `elementtype`は`0`=host, `1`=map, `2`=trigger, `3`=host group, `4`=image。
  imageは`2`ではなく`4`（`2`はtrigger）。誤って`2`を指定すると
  `"Incorrect value for field \"elements\": cannot be empty."`という紛らわしいエラーになる
  （実際の原因はelementtype違いであってelementsの中身ではない）。
- host要素（`elementtype: 0`）は`elements`が必須（空だとエラー）、image要素
  （`elementtype: 4`）は`elements`キー自体を省略する（`[]`を渡すとこちらもエラーになる）。

## 12. 公式テンプレートの紐付け(ICMP ping・障害トリガー等)

[5章](#5-snmpホストの登録監視対象の追加)の手順で作った各ホストは、初期状態では`sysDescr`を
取るだけのカスタムアイテム1個しか持たない。Zabbix公式テンプレートを紐付けると、ICMP
到達性・CPU/メモリ・全インターフェースのトラフィックと状態・障害トリガーがまとめて有効になる。

### 12.1 前提: fpingの確認

ICMP ping系アイテム（`icmpping`/`icmppingloss`/`icmppingsec`。Simple checkと呼ばれる種別で、
Zabbix Agentのインストール有無に関係なくZabbix server自身がICMPを送って測定する）には
`fping`（SUIDでroot権限を持つバイナリ）が必要。Zabbix Appliance 7.4.13には
`/usr/sbin/fping`が最初から導入・SUID設定済みで、追加作業なしに使える
（`which fping`、`ls -la /usr/sbin/fping`で確認できる）。IPv6用の`fping6`は入っていないが、
本トポロジーはIPv4のみなので問題ない。

### 12.2 テンプレートを選ぶ

`template.get`（または`Data collection > Templates`の検索）で、Cisco機器向けの公式テンプレートを
確認できる。ルーター(IOSv)・スイッチ(IOSvL2)いずれも「Cisco IOS by SNMP」で問題なく動作する。

| テンプレート | 用途 |
|---|---|
| `Cisco IOS by SNMP` | Cisco IOS系機器全般向け。ICMP ping・CPU・メモリ・インターフェース検出(LLD)・ハードウェア情報・障害トリガーを一式含む |
| `ICMP Ping` | ping疎通のみの汎用テンプレート。**`Cisco IOS by SNMP`は内部でこれを取り込み済みのため、単独では使わない**（下記12.3参照） |

### 12.3 ハマった点: テンプレートの重複リンクはエラーになる

`ICMP Ping`と`Cisco IOS by SNMP`を両方直接ホストに紐付けようとすると、
`"Cannot inherit item with key \"icmpping\" ... because an item with the same key is already inherited from template \"ICMP Ping\""`
というエラーになる。`Cisco IOS by SNMP`は`ICMP Ping`をテンプレート内部で既にリンクしている
（テンプレートのテンプレート、というZabbixの入れ子構造）ため、**`Cisco IOS by SNMP`だけを
直接リンクすれば`ICMP Ping`のアイテム/トリガーも自動的についてくる**。二重にリンクする必要はない。

```json
{
  "jsonrpc": "2.0",
  "method": "host.update",
  "params": {"hostid": "<対象のhostid>", "templates": [{"templateid": "10218"}]},
  "id": 1
}
```

（`templates`パラメータは既存のテンプレートリンクを丸ごと置き換える。追加ではなく上書きな点に注意）

`templateid`はZabbixインスタンスごとに異なる場合があるため、`template.get`で
`"Cisco IOS by SNMP"`を検索して確認すること。

### 12.4 IOSvL2(スイッチ)側で一部アイテムが「unsupported」になる点について

`Cisco IOS by SNMP`をIOSvL2スイッチにリンクすると、ファン/電源/温度センサー、CPU、メモリ、
ハードウェアシリアル番号などの一部アイテムが`state: 1`（unsupported）になり、
`"No Such Object available on this agent at this OID"`のエラーが付く。これは仮想スイッチ
イメージがそれらのMIB（entPhysicalTable、ciscoMemoryPool等）を実装していないためで、
異常ではない。ICMP ping・インターフェースのトラフィック/状態・sysDescr等、対応する項目は
問題なく動作する。IOSv(ルーター)側はCPU/メモリを含めほぼ全項目が正常に取得できる。

### 12.5 実機での動作確認(2026-08)

10台全てに`Cisco IOS by SNMP`を紐付け、以下を実際に確認した。

- ICMP ping: 全ホストで`icmpping=1`（到達）、応答時間数msで即座に値が入る
- インターフェース自動検出: `SW-TYO-A`（16アダプタ）で全16ポート分のトラフィック/エラー/
  discard/状態/速度アイテムが自動生成された
- 障害トリガー: TYO-RTRだけで34件自動生成（Link down、High CPU utilization、
  High memory utilization、High error rate、High bandwidth usage、Device has been replaced、
  Host has been restarted、No SNMP data collection 等）
- **実際のアラート発火→自動解消を確認**: STPでblocking状態（実トラフィックへの影響なし）の
  `SW-TYO-B`の`GigabitEthernet0/1`を一時`shutdown`したところ、
  `Cisco IOS: Interface Gi0/1(): Link down`（severity: Average）が即座に`problem.get`に
  現れ、`no shutdown`で復旧後は次のポーリングで自動的にクローズされた
  （`problem.get`の結果が空に戻ることを確認）。監視・アラートのパイプラインが
  実機で正しく動作していることを実証済み。

## 13. グローバルスクリプト(Ping/Traceroute/Detect OS)

ホスト名のコンテキストメニュー（Web UIでホスト名をクリック）から実行できる、Zabbix標準の
「グローバルスクリプト」機能（`Alerts > Scripts`。Zabbixサーバー自身がOSコマンドを実行し、
結果をポップアップで返す）。[12章](#12-公式テンプレートの紐付けicmp-ping障害トリガー等)の
アイテムレベルの「Execute now」（アイテムの再ポーリング）とは別の機能で、初期状態では
無効化されている。

### 13.1 有効化(EnableGlobalScripts)

Zabbix Appliance 7.4.13は`/etc/zabbix/zabbix_server.conf`で明示的に

```
EnableGlobalScripts=0
```

と無効化している（コメントアウトされたデフォルト値は`1`）。有効にするには値を`1`に変更し、
`zabbix-server`を再起動する。

```
sed -i 's/^EnableGlobalScripts=0/EnableGlobalScripts=1/' /etc/zabbix/zabbix_server.conf
systemctl restart zabbix-server
```

**セキュリティ上の注意**: この機能はZabbixサーバー上でOSコマンドを実行する経路のため、
有効にするとWeb UI経由でZabbixサーバー自体にコマンドを実行できるユーザーが増えることになる。
実運用環境ではリスクとして意図的に無効化されている設定であり、有効化するかどうかは
環境のセキュリティ要件に応じて判断すること（本ラボのような隔離環境では実用上のリスクは低い）。

### 13.2 標準搭載スクリプトの動作確認と修正

`script.get`で確認できる既定のスクリプトは3つ。`script.execute`（`{"scriptid":..., "hostid":...}`）
でAPI経由でも実行・動作確認できる。

| scriptid | 名前 | コマンド | 本環境での結果 |
|---|---|---|---|
| 1 | Ping | `ping -c 3 {HOST.CONN}; ...` | そのまま動作（`fping`は関係なく、OSの`ping`コマンドを直接叩く） |
| 2 | Traceroute | `/bin/traceroute {HOST.CONN}` | **`traceroute`コマンドが未インストールのため失敗**していた |
| 3 | Detect operating system | `sudo /usr/bin/nmap -O {HOST.CONN}` | **`nmap`が未インストールのため失敗**（sudoのパスワード要求が先に出るが、直しても根本的にnmap本体が無い） |

**Traceroute**: `traceroute`は無いが`tracepath`（root権限不要、追加インストール不要）が
最初から入っているため、スクリプトのコマンドを書き換えて解決した。

```json
{
  "jsonrpc": "2.0",
  "method": "script.update",
  "params": {"scriptid": "2", "command": "tracepath {HOST.CONN}"},
  "id": 1
}
```

実行結果例（TYO-RTR宛）:
```
 1?: [LOCALHOST]                      pmtu 1500
 1:  _gateway                                              5.226ms reached
 1:  _gateway                                              5.928ms reached
     Resume: pmtu 1500 hops 1 back 1
```

**Detect operating system（nmap）**: 有効化できなかった。理由は次の2つ:
- `nmap`コマンド自体が未インストール
- 本ラボ環境はインターネットに出られない（`MON-TYO`のeth0側`10.1.1.0/24`はラボ内専用、
  eth1側`192.168.80.0/24`もVMware host-onlyネットワークで外部ルートが無い。
  [10章](#10-ホストpcからweb-uiに直接アクセスする任意)参照）ため、`yum install nmap`のような
  オンライン導入もできない

`sudo`権限（zabbixユーザーがパスワード無しで`nmap`を実行できるようにするsudoers設定）は
根本原因ではないため対処していない。この機能を使いたい場合は、`nmap`パッケージを含んだ
アプライアンスイメージを別途用意するか、インターネットに出られるネットワーク構成に
変更した上で導入する必要がある。

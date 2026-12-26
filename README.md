# gns3lab

GNS3の構築を自動化するCLIツール。containerlabのように、トポロジをYAMLで定義して `deploy` / `destroy` するだけで使えます。

## セットアップ

```
pip install -e .
```

`gns3lab_config.yml.example` をコピーして `gns3lab_config.yml` を作成し、GNS3サーバーの接続情報を入力してください（このファイルはgit管理外です）。

```yaml
server:
  base: http://<GNS3サーバー>:3080/v2
  user: <ユーザー名>
  password: <パスワード>
```

同様に `gns3lab_templates.yml.example` をコピーして `gns3lab_templates.yml` を作成してください
（こちらもgit管理外）。トポロジーYAMLの `template:` に書く役割名と、あなたのGNS3サーバーに
実際に登録されているテンプレート名との対応表です。詳しくは後述の「テンプレート対応表」を参照してください。
GUIを使う場合はファイルを手で作らなくても「テンプレート対応」タブから作成・編集できます。

Pythonを入れずに使いたい場合は、[exeのビルド](#exeのビルドpythonなし環境向け)を参照してください。

## 別の環境（他の人のPC）へ移植するとき

このツールはリポジトリのコードだけでなく、**接続先のGNS3サーバー側の状態**にも依存します。
移植先ごとに1〜3すべてを合わせる必要があります。

### 1. アクセス先とアカウント（`gns3lab_config.yml`）

- `gns3lab_config.yml` は `.gitignore` 対象なので、`git clone` しただけでは付いてきません。
  フォルダごとコピーして渡す場合は、実際のパスワードが平文で入っているため、渡す前に
  `gns3lab_config.yml` を削除して `gns3lab_config.yml.example` だけ残してください。
- 移植先では `gns3lab_config.yml.example` をコピーして `gns3lab_config.yml` を作り、その環境に
  合わせて書き換えます。

  | 項目 | 確認方法 |
  |---|---|
  | `base`（GNS3サーバーのURL） | GNS3 GUIの `Edit > Preferences > Server > Local Server` にある Host/Port。同じPC上でGNS3を動かす場合は `http://127.0.0.1:<port>/v2` |
  | `user` / `password` | 同じ画面の Authentication欄。または `%APPDATA%\GNS3\<version>\gns3_server.ini`（GNS3 2.xの場合）の `[Server]` セクションにある `user` / `password`（`auth = True` の場合のみ必要。`auth = False` なら認証自体不要で `user`/`password` は空でも動きます） |

- 実行時にこのファイルが無いと `設定ファイルが見つかりません` というエラーで即終了するので、
  移植直後に何か動かない場合はまずここを確認してください。

### 2. テンプレートの登録（GNS3サーバー側）

トポロジーYAMLの `template:` は**役割名**（例: `ios-router`）で、下記3のテンプレート対応表を
介して実テンプレート名に解決されます。解決先の実テンプレートが移植先のGNS3サーバーに
登録されていなければ `deploy` はテンプレート未検出のエラーで失敗します。

- 移植先でまず次を実行し、実際に使えるテンプレート名を確認します。

  ```
  gns3lab templates
  ```

- `c3725` などのDynamips系ルータテンプレートは、**移植先のGNS3に同じIOSイメージが登録されて
  初めて使えます**。GNS3自体はCisco IOSイメージを配布していない（ライセンスの都合）ため、
  IOSイメージは利用者側で用意し、GNS3 GUIの `Edit > Preferences > Dynamips > IOS Routers`
  （または `File > Import appliance` でのアプライアンス取り込み）からテンプレートとして
  登録しておく必要があります。`VPCS` / `Ethernet switch` / `NAT` はGNS3に標準搭載されている
  ため追加作業は不要です。

### 3. テンプレート対応表（`gns3lab_templates.yml`）

`gns3lab_config.yml` と同様に `.gitignore` 対象・環境ごとに固有の必須ファイルです。
`gns3lab_templates.yml.example` をコピーして作成するか、GUIの「テンプレート対応」タブで作成します。

```yaml
templates:
  vpcs: VPCS
  switch: Ethernet switch
  nat: NAT
  ios-router: c3725                          # 環境によっては c7200 等に読み替え
  iosv-router: "Cisco IOSv 15.9(3)M12"
  asav-firewall: "Cisco ASAv 9.24.1 CML"
  iosvl2-switch: "Cisco IOSvL2 15.2(20200924:215240)"  # STP/VLAN検証用のL2スイッチ
```

- トポロジーYAML側の `template:` は常にこの対応表のキー（役割名）を書きます。
  `deploy` 実行時にこのファイルを見て実際のテンプレート名に解決してからノードを作成します。
- 対応表に無い役割名が指定された場合、または対応表ファイル自体が無い場合は、
  `deploy` はエラーで停止します（フォールバックはありません）。
- 対応表のパスは `gns3lab deploy -m <パス>` で変更できます（省略時はカレントディレクトリの
  `gns3lab_templates.yml`）。
- GUI（`gns3lab-gui`）の「テンプレート対応」タブなら、YAMLを手で書かなくても
  役割名と実テンプレート名を表形式で編集でき、実テンプレート名は「サーバーのテンプレート
  一覧を取得」ボタンでドロップダウンから選べます。「トポロジ編集タブから未登録の役割名を追加」
  ボタンで、今編集中のトポロジーYAMLが使っている役割名のうち未登録のものだけを自動検出できます。
- **注意**: 役割名はあくまで名前解決のためのエイリアスです。`config:` に書く投入内容は
  機種依存（例: c3725系は `FastEthernet0/0`、IOSv系は `GigabitEthernet0/0`）なので、
  対応表で全く異なるプラットフォームに差し替えると `config:` の内容と機種が一致しなくなります。
  同じインターフェース構成・CLI体系を持つ機種同士（例: `c3725` ↔ `c7200`）の読み替えに使ってください。
- SONiC-VS/FRR/Cumulus VX/OPNsense/MikroTik CHR/OpenWrtなど無料で導入済みの機種の特徴・
  ログイン情報・基本操作は [free-appliances-guide.md](docs/free-appliances-guide.md) を参照。

## 使い方

### 1. 使えるテンプレート名を確認し、対応表に登録する

```
gns3lab templates
```

`name` 列の値を `gns3lab_templates.yml` の対応表（役割名 → 実テンプレート名）に登録します。
GUIなら「テンプレート対応」タブで、ドロップダウンから選んで登録できます。

`ports` 列には、そのテンプレートが持つアダプタ/ポート構成を表示します（`links:` に書く
`ノード名:adapter/port` の目安）。

- VPCS: `1adapter (0/0固定)`
- Ethernet switch / hub: `8ports (0/0-7/0)` のようにポート数と範囲
- QEMU/Docker/IOU系（IOSv、ASAvなど）: `4adapters (0/0-3/0)` のようにアダプタ数と範囲
- Dynamips系（c3725など）: `slot0=GT96100-FE, slot1=NM-4E` のようなスロット構成
  （スロットに挿さっているカード種別によってポート数が変わるため、具体的な本数までは
  算出していません。カード名から判断してください）

### 2. トポロジをYAMLで定義する

`examples/topology.yml` を参考に、好きな構成のファイルを作成します。
`template:` には `gns3lab_templates.yml` に登録した役割名を書きます。

```yaml
name: mixed_lab

nodes:
  R1:
    template: l3-switch
    x: 0
    y: -200
  SW1:
    template: l2-switch
    x: 0
    y: 0
  PC1:
    template: vpcs
    x: -150
    y: 200

links:
  - [R1:0/0, SW1:0/0]
  - [SW1:0/1, PC1:0/0]
```

```yaml
# gns3lab_templates.yml 側
templates:
  l3-switch: Cisco_L3SW
  l2-switch: Cisco_L2SW
  vpcs: VPCS
```

- `nodes`: ノード名 → 役割名（`template:`）・座標
- `links`: `[ノード名:adapter/port, ノード名:adapter/port]` の形式で2端点を指定
- 対応表に無い役割名を指定すると `deploy` はエラーで停止します。詳しくは前述の
  「3. テンプレート対応表」を参照してください。

トポロジー例は `examples/` ディレクトリにまとめています:

- `examples/topology.yml`: MPLS L3VPN検証ラボ（基本的な構成例）
- `examples/financial_wan_topology.yml`: 東京DC(本番)/大阪DC(DR)/本店をWAN経由で接続し、ASAvファイアウォールでDMZを分離した金融系トポロジー
- `examples/wan_gre_mpls_redundancy.yml`: MPLSプライマリ経路 + GRE over IPsec VPNバックアップ経路によるWAN冗長化トポロジー
  - 設計書: [基本設計書](docs/wan-redundancy-basic-design.md) / [詳細設計書](docs/wan-redundancy-detailed-design.md)
- `examples/ipsec_gre_ospf_topology.yml`: 2拠点をIPsec上のGREトンネルで接続しOSPFを流すトポロジー。
  各拠点はアクセスRT配下にhost(OSPF)とserver(static route + redistribute)を収容する
  - 設計書: [基本設計書](docs/ipsec-gre-ospf-basic-design.md) / [詳細設計書](docs/ipsec-gre-ospf-detailed-design.md)
  - 構築手順書: [ipsec-gre-ospf-construction-guide.md](docs/ipsec-gre-ospf-construction-guide.md)
- `examples/nat_topology.yml`: 内部LAN(PC1/PC2/SVR1) - NATルーター(R1) - 外部ホスト(EXT-PC) による
  動的PAT(overload)と静的NATの検証トポロジー
  - 設計書: [基本設計書](docs/nat-basic-design.md) / [詳細設計書](docs/nat-detailed-design.md)
- `examples/vxlan_evpn_topology.yml`: SPINE(FRR, BGP EVPN Route Reflector) - LEAF1/LEAF2
  (Cumulus VX, VTEP) によるVXLAN/EVPNファブリック。L2VNI 10010でPC1/PC2のセグメントを
  ストレッチする
  - 設計書: [基本設計書](docs/vxlan-evpn-basic-design.md) / [詳細設計書](docs/vxlan-evpn-detailed-design.md)
- `examples/three_site_dc_interconnect_topology.yml`: 東京DC/大阪DC/名古屋DCの3拠点をCisco機器
  で接続する中規模データセンター間トポロジー。拠点間はIPsec保護GREトンネルのフルメッシュ +
  eBGP、拠点内はOSPF(東京・名古屋、それぞれ別プロセス)/EIGRP(大阪)とし境界ルーターで
  IGP<->BGPを相互再配布(route-mapのtagでループ防止)。名古屋のレガシーセグメントはstatic route
  + redistribute staticでOSPFへ、各拠点アクセス層はIOSvL2スイッチ2台の冗長ループをSTP
  (Rapid PVST+)で保護する。監視サーバー`MON-TYO`(Zabbix Appliance)が東京DC LANに常駐し、
  全拠点のRTR/L2スイッチをSNMP v2cでポーリングする(監視サーバーの組み込み例)
  - 設計書: [基本設計書](docs/three-site-dc-interconnect-design.md)
  - 監視サーバー導入手順: [zabbix-monitoring-guide.md](docs/zabbix-monitoring-guide.md)
- `examples/junos_ccc_ring_topology.yml`: Junos(vJunos-router)×3 + IOU L2スイッチ×3 のリング構成。
  PE1-PE2間をMPLS/LDP上のCCC(ethernet-ccc + l2circuit)疑似回線で結び、SW1-SW3-SW2の
  リングを閉じる。Rapid PVST+のブロッキングポートがCCC区間に乗ることや、スイッチ間リンク
  障害時にCCC経由へ迂回することを確認できる。MPLSコアは PE1-PE2 直結に加えて P1 経由の
  冗長経路(OSPF metric + BFD)を持ち、直結断でも疑似回線は Up のまま P1 経由に切り替わる
  (JunosはQEMU系のためconfigは手動投入、IOUは自動投入)
  - 構成図: [物理構成図・論理構成図](docs/junos-ccc-ring-design.md)
  - 検証報告: [junos-ccc-ring-verification-report.md](docs/junos-ccc-ring-verification-report.md)（GNS3実機検証済み）
- `examples/video_streaming_topology.yml`: 動画配信テスト。配信サーバー(nginx + ffmpeg)から視聴端末へ、
  ユニキャスト(HTTP/HLS/RTMP)とマルチキャスト(PIM-SM)で配信し、帯域や障害時の動きを比較する
  (c3725ルーターは自動投入、DockerノードのIP設定は手動。GNS3実機検証済み)
  - 手順書: [video-streaming-guide.md](docs/video-streaming-guide.md)

### 2b. ノードに初期設定を持たせる（config自動投入）

各ノードに `config:` を書いておくと、`deploy` でノードを起動した直後にコンソール（telnet）
経由でCLIを自動投入します。GNS3のREST APIには設定注入用の専用エンドポイントが無いため、
実機のコンソールに接続してコマンドを打鍵する方式で代用しています。

```yaml
nodes:
  R1:
    template: ios-router
    x: 0
    y: 0
    config: |
      hostname R1
      interface FastEthernet0/0
       ip address 10.0.0.1 255.255.255.0
       no shutdown

  PC1:
    template: vpcs
    x: 0
    y: 200
    config: |
      ip 10.0.0.10 255.255.255.0 10.0.0.1
      save
```

- 対応ノード種別: dynamips/IOU系ルータ（`enable` → `configure terminal` → 設定投入 →
  `end` → `write memory`）、VPCS（プロンプト待ちで行ごとに投入）、SONiC-VS（`platform: sonic`
  を指定したQEMUノードのみ。下記参照）。それ以外の種別は自動投入できないため警告を出して
  スキップします。
- enableパスワードが設定されているテンプレートの場合は `enable_password:` をノードに
  追加してください。

**SONiC-VSへの自動投入（`platform: sonic`）**

SONiC-VSはIOSと違い「ログイン→bashシェル」のモデルのため、`platform: sonic` を指定した
ノードだけ専用のログイン→`vtysh`投入ロジックを使います。

```yaml
nodes:
  sw1:
    template: sonic-switch
    platform: sonic          # これが無いと他のQEMU系同様「未対応」でスキップされる
    x: 0
    y: 0
    # username / password省略時は admin / YourPaSsWoRd (SONiC-VSのデフォルト)
    config: |
      router bgp 65000
       neighbor 10.0.0.2 remote-as 65001
       address-family ipv4 unicast
        neighbor 10.0.0.2 activate
       exit-address-family
```

- ログイン（`login:`→ユーザ名→`Password:`→パスワード）→ `vtysh` → `configure terminal`
  → 各行投入 → `end` → `write memory` → `exit` という流れで投入します。
- `config:` に書けるのは **vtysh (FRR) が扱うルーティング設定**（`router bgp`/`router ospf`/
  `ip route`/`route-map` など）のみです。インターフェースIPやVLANなどSONiC本体の
  `config_db` 側の設定（`sudo config interface ip add ...` 等）は対象外のため、
  GNS3コンソールから手動で投入してください。
- SONiC-VSは起動に数分かかる（swss/syncd/bgp/teamd等の複数dockerコンテナが立ち上がる）
  ため、ログインプロンプト検出は最大300秒待った上でタイムアウトします。
- 投入結果はノードごとに `ノード名: OK` / `ノード名: 失敗 - 理由` の形式で表示され、
  1ノードの失敗が他ノードの投入を止めることはありません。
- タイミング依存の自動操作のため、初回はGNS3のWebUIでコンソールを開いて実際に
  投入されたか目視確認することをおすすめします（dynamips系ノードは起動〜プロンプト
  表示までに数十秒かかることがあり、最大180秒待った上でタイムアウトします）。

### 3. デプロイ

```
gns3lab deploy examples/topology.yml
```

プロジェクト作成 → ノード作成 → リンク作成 → 全ノード起動 → (config定義があれば)設定投入、
まで一括で行います。

- `--no-start`: ノードを起動しない（起動しないため設定投入も自動でスキップされます）
- `--no-config`: ノードは起動するが、`config:` の自動投入は行わない
- `-m/--template-map`: テンプレート対応表のパスを指定（省略時はカレントディレクトリの
  `gns3lab_templates.yml`。ファイルが無い場合や、使われている役割名が対応表に無い場合は
  エラーで停止します）

```
gns3lab deploy examples/topology.yml --no-config
```

同名プロジェクトが既に存在する場合はエラーになります（先に `destroy` してください）。

### 3b. 起動中のプロジェクトへ設定だけ再投入する

`examples/topology.yml` の `config:` を書き換えた後、プロジェクトを作り直さずに設定だけ
再投入したい場合は `configure` を使います。

```
gns3lab configure examples/topology.yml
```

- `topology.yml` の `name` からプロジェクトを検索し、既存ノードの一覧を取得した上で、
  `config:` が定義されているノードへ再投入します。
- プロジェクトが見つからない場合はエラーになります（先に `deploy` してください）。
- ノードが存在しない、または停止中の場合はそのノードだけスキップし、他のノードへの
  投入は続行します。

### 4. 状態確認

```
gns3lab list
```

サーバー上の全プロジェクトを name / status / project_id で一覧表示します。

指定したプロジェクトの中身（ノードごとのテンプレート/status/コンソールポートと、
リンクの接続関係）まで見たい場合は `status` を使います。

```
gns3lab status mixed_lab
```

```
Project: mixed_lab  status=opened  project_id=xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx

name                 template                     status     console
------------------------------------------------------------------------------------------
PC1                  VPCS                         started    127.0.0.1:5001
R1                   Cisco_L3SW                    started    127.0.0.1:5002
SW1                  Cisco_L2SW                    started    127.0.0.1:5003

links (2):
  R1:0/0 -- SW1:0/0
  SW1:0/1 -- PC1:0/0
```

トポロジーYAMLを介さず、**GNS3サーバー側の現在の実際の状態**を直接取得して表示するため、
手動でノードを追加/変更したプロジェクトの状態確認や、`deploy` が失敗した際の途中経過確認にも使えます。

### 4b. 起動中のコンフィグ・状態をローカルへ保存する（backup）

```
gns3lab backup junos_ccc_ring_lab --junos-password Juniper123
```

起動中の各ノードのコンソールに接続し、現在のコンフィグと状態（インタフェース情報・ルーティング
テーブル・ログなど）をテキストファイルで保存します。GNS3のREST APIには起動中の設定を取り出す
エンドポイントが無いため、`deploy` の設定投入と同じくコンソール（telnet）経由で取得します。

```
backups/junos_ccc_ring_lab_20261207_233652/
  PE1_20261207_233652.txt          # コンフィグ（そのまま投入にも使える）
  PE1_20261207_233652_status.txt   # 状態（コマンドごとに見出し付きで1ファイルにまとめる）
  SW1_20261207_233652.txt
  SW1_20261207_233652_status.txt
  ...
```

ファイル名は `装置名_日付_時刻.txt`（コンフィグ）と `装置名_日付_時刻_status.txt`（状態）で、
時刻は各装置の取得開始時刻です。

| 機種（判定方法） | コンフィグ | 状態ファイルのコマンド |
|---|---|---|
| IOS / IOU（node_type が dynamips・iou、QEMU の IOSv・CSR 等） | `show running-config` | show version / show ip interface brief / show interfaces / show ip route / show cdp neighbors / show vlan brief / show interfaces trunk / show spanning-tree / show logging |
| Junos（QEMU でテンプレート名に junos・vsrx・vmx 等を含む） | `show configuration`（`--junos-format set` で set 形式） | show version / show interfaces terse / show interfaces / show route / show ospf neighbor / show bgp summary / show ldp session / show l2circuit connections / show lldp neighbors / show log messages の末尾200行 |
| SONiC（テンプレート名に sonic を含む） | vtysh の `show running-config` と `show runningconfiguration all` | show interfaces status / show ip interfaces / vtysh の show ip route・show bgp summary / show logging の末尾200行 |

VPCS・組み込みスイッチ・Cloud など上記以外のノードと、停止中のノードはスキップします。
その機種で使えないコマンド（ルーターの show vlan brief など）はエラー出力がそのまま記録されます。

主なオプション:

- `-o DIR`: 保存先（省略時は `./backups`）。この下に `<プロジェクト名>_<日付>_<時刻>/` を作ります
- `--nodes PE1,SW1`: 対象ノードを限定（省略時は全ノード）
- `--junos-user` / `--junos-password`: Junos がログアウト状態のときのログイン情報（既定ユーザーは root）。
  パスワードは環境変数 `GNS3LAB_JUNOS_PASSWORD` でも指定できます
- `--enable-password`: IOS の enable パスワード（環境変数 `GNS3LAB_ENABLE_PASSWORD` でも可）
- `--no-status`: 状態ファイルを保存せず、コンフィグだけ保存
- `--parallel N`: 同時に取得するノード数（既定 6）

注意点:

- Junos はシリアルコンソールの表示が遅く、状態ファイルまで取ると1台あたり1分強かかります
  （`show interfaces` だけで30秒程度）。ノードは並行して取得するので、全体の時間は最も遅い1台分です。
- ログアウト状態の Junos には自分でログインし、取得後にログアウトして元の状態に戻します。
  すでにログイン済みのセッションはそのまま使います（Junos が設定モードの場合は、未コミットの
  変更を壊さないよう `run show ...` で取得します）。IOS が設定モードのままの場合は `end` で
  特権モードに戻してから取得します。
- コンソールは他の人の GNS3 コンソール画面と共有されるため、取得中のコマンドと出力はその画面にも表示されます。
- 取得したコンフィグにはパスワードのハッシュ等が含まれます。`backups/` は `.gitignore` 済みです。

### 4c. 装置ごとのログをローカルへ保存する（logs）

```
gns3lab logs video_streaming_lab
gns3lab logs video_streaming_lab --nodes SV1,R1 --lines 300
```

起動中の各ノードからログだけを取得し、装置ごとに1つのテキストファイルで保存します。

```
backups/video_streaming_lab_20261227_002953_logs/
  R1_20261227_002953_log.txt
  SV1_20261227_002953_log.txt
```

| 機種 | 取得する内容 |
|---|---|
| IOS / IOU | `show clock` と `show logging`（ログバッファ全体） |
| Junos | `show system uptime` と `show log messages` の末尾 |
| SONiC | `date` と `show logging` の末尾 |
| Docker | `/var/log` と `/tmp` の `*.log` などの末尾（補助コンソール経由。パッケージ導入時のログは除く） |

- `--lines N`: 取得する末尾の行数（既定 1000。IOS は常にログバッファ全体）
- `-o` / `--nodes` / `--junos-user` / `--junos-password` / `--enable-password` / `--parallel` は `backup` と同じです
- ログを取得できない装置（VPCS・組み込みスイッチなどの未対応機種、停止中のノード、ログバッファが無効の IOS、
  ログファイルの無いコンテナ）は、理由を表示してスキップします。ファイルは作りません
- c3725 など、IOS によってはログバッファが既定で無効です。`logging buffered 64000` を設定すると、以後のログを取得できます
- GUI では「コンフィグ・ログ保存」タブの「ログを保存」ボタンで取得できます

### 5. 削除

```
gns3lab destroy mixed_lab
```

プロジェクト名（または project_id）を指定すると、全ノードを停止してからプロジェクトを削除します。

プロジェクト名を覚えていなくても、`deploy` に使ったトポロジーファイルをそのまま渡せます
（ファイル内の `name:` を自動で読み取ります）。

```
gns3lab destroy examples/nat_topology.yml
```

## GUI（サブコマンドをタブで選択）

コマンドを覚えなくても使えるGUI版があります。

```
gns3lab-gui
```

（`pip install -e .` 済みであれば上記コマンドで起動します）

タブ構成:

- **トポロジ編集 / Deploy**: 起動時に最初に開くタブ。左側でYAMLを直接編集でき、入力を止めて
  少し経つと右側の構成図（ノード種別ごとに色分けしたCanvas図）が自動的に再描画されます。
  YAMLが壊れていてもアプリはクラッシュせず、右下にエラー内容が表示されるだけです。
  「開く...」「保存」ボタンでファイルの読み込み・上書き保存ができます。下部のDeploy欄で
  テンプレート対応表（`gns3lab_templates.yml`）の指定、「起動しない (--no-start)」
  「設定を投入しない (--no-config)」のチェック、「Deploy 実行」ができます。編集中のYAMLを
  そのままデプロイするので、タブを切り替える必要はありません。隣の「設定を再投入
  (configure)」ボタンは、既存プロジェクトを作り直さずに `config:` だけを再投入します
  （`gns3lab configure` と同じ）。
- **プロジェクト管理**: 「一覧を更新」でサーバー上の全プロジェクト（name/status/project_id）を
  表形式で表示。行をクリックして選択した状態で、「選択したプロジェクトの状態を表示」
  （`gns3lab status` 相当。ノードのテンプレート/status/コンソールポートとリンク一覧を表示）や
  「選択したプロジェクトを削除」（確認ダイアログの後に停止・削除）を実行できます。
  プロジェクト名を手入力する必要はありません。「選択したプロジェクトのコンフィグ・ログを保存...」で
  「コンフィグ・ログ保存」タブに切り替わります。
- **コンフィグ・ログ保存**: 起動中プロジェクトの各ノードのコンフィグと状態、またはログをテキストファイルで保存します
  （`gns3lab backup` / `gns3lab logs` と同じ。[4b](#4b-起動中のコンフィグ状態をローカルへ保存するbackup)・
  [4c](#4c-装置ごとのログをローカルへ保存するlogs) 参照）。
  プロジェクトを選ぶとノード一覧（状態・取得方式・コンソール）が表示され、
  行を選択するとそのノードだけ、選択しなければ起動中の対応ノードすべてを保存します。
  保存先、状態ファイルの有無、Junos の形式（階層 / set）、Junos のユーザー・パスワード、
  IOS の enable パスワードを指定でき、「フォルダを開く」で保存先をエクスプローラーで開けます。
- **templates**: 利用可能なテンプレート名を一覧表示。
- **テンプレート対応**: `gns3lab_templates.yml`（役割名 → 実テンプレート名）をGUIで編集。
  「サーバーのテンプレート一覧を取得」でGNS3サーバー上の実テンプレート名をドロップダウンの
  選択肢として取得し、「行を追加」で役割名と実テンプレート名の組を追加、行右の「削除」で
  1行だけ削除できます。「トポロジ編集タブから未登録の役割名を追加」を押すと、
  「トポロジ編集 / Deploy」タブで今開いているYAMLが使っている役割名のうち対応表に無いものだけを
  自動検出して空欄の行として追加します。「保存」で指定パスに書き出します。

実行結果は下部の出力欄にリアルタイム表示されます。

## exeのビルド（Pythonなし環境向け）

Windows用の単体exeを作る手順です。Pythonが必要なのは**ビルドするPCだけ**で、exeを使うPCには不要です。

| ファイル | 内容 |
|---|---|
| `gns3lab-gui.exe` | GUI版。ダブルクリックで起動 |
| `gns3lab.exe` | CLI版。PowerShell などから実行 |

### 1. 準備（初回のみ）

[Python](https://www.python.org/downloads/windows/) 3.9以上と [Git](https://git-scm.com/downloads/win) を
インストールし、PowerShell で次を実行します。

```powershell
git clone https://github.com/yupiro/GNS3_auto_topology.git
cd GNS3_auto_topology
python -m venv .venv
.\.venv\Scripts\python -m pip install -e . pyinstaller
```

`-e .` を省くと必要なライブラリ（requests / PyYAML）が入らず、exeを作れても起動時にエラーになります。

### 2. ビルド

`GNS3_auto_topology` フォルダで実行します。必要な方だけでも構いません。

```powershell
# GUI版 → dist\gns3lab-gui.exe
.\.venv\Scripts\pyinstaller --noconfirm gns3lab-gui.spec

# CLI版 → dist\gns3lab.exe
.\.venv\Scripts\pyinstaller --noconfirm gns3lab.spec
```

最後に `Build complete!` と表示されれば完了です。

### 3. 配布・実行

exeと次のファイルを同じフォルダに置きます。

```
任意のフォルダ/
  gns3lab-gui.exe          # または gns3lab.exe
  gns3lab_config.yml       # gns3lab_config.yml.example をコピーして接続先を記入
  gns3lab_templates.yml    # gns3lab_templates.yml.example をコピーして編集 (GUIでも作成可)
  topology.yml             # デプロイするトポロジー (examples/ からコピーなど)
```

GUI版はダブルクリックで起動します。CLI版はそのフォルダで実行します。

```powershell
.\gns3lab.exe templates
.\gns3lab.exe deploy topology.yml
```

`gns3lab_config.yml` にはパスワードが平文で入るため、他の人に渡すときは含めないでください。

### 更新するとき

exeは自動では更新されません。最新のソースを取得してから、手順2をもう一度実行します。

```powershell
git pull
.\.venv\Scripts\python -m pip install -e .
```

### うまくいかないとき

| 症状 | 対処 |
|---|---|
| ビルド中に `PermissionError`（アクセスが拒否されました） | 起動中の `gns3lab-gui.exe` を閉じてから、もう一度ビルドする |
| 起動時に `No module named 'requests'` / `'yaml'` | 手順1の `pip install` を実行してから、もう一度ビルドする |
| `設定ファイルが見つかりません` | `gns3lab_config.yml` をexeと同じフォルダに置き、CLI版はそのフォルダに移動して実行する |
| 「WindowsによってPCが保護されました」と表示される | 署名のないexeのため。自分でビルドしたものなら「詳細情報」→「実行」で起動できる |
| 新しい機能が画面に出ない | 古いexeを使っている。`dist\` のexeと置き換える |

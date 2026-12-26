# 動画配信テスト 構築・確認手順

- **対象トポロジー**: [`video_streaming_topology.yml`](../examples/video_streaming_topology.yml)
- **ステータス**: GNS3実機検証済み（2026-12-26、[結果](#7-検証結果)）。WEB1 の画面（VNC）での目視だけ未確認

同じ動画を、視聴者ごとに1本ずつ送るユニキャスト（HTTP / HLS / RTMP）と、1本を途中で複製する
マルチキャスト（PIM-SM）で配信し、再生品質・帯域・障害時の動きを比較する。

## 1. 構成

```mermaid
flowchart TB
    SV1["SV1 配信サーバー<br/>10.1.1.10"] ---|"Fa0/0"| R1["R1 (RP 1.1.1.1)"]
    R1 ---|"Fa0/1 ― Fa0/0<br/>10.0.12.0/30"| R2["R2"]
    R1 ---|"Fa1/0 ― Fa0/0<br/>10.0.13.0/30"| R3["R3"]
    R2 ---|"Fa1/0 ― Fa1/0<br/>10.0.23.0/30"| R3
    R2 ---|"Fa0/1"| CL1["CL1 視聴端末<br/>10.2.1.10"]
    R2 ---|"Fa2/0"| WEB1["WEB1 Firefox<br/>10.2.2.10"]
    R3 ---|"Fa0/1"| CL2["CL2 視聴端末<br/>10.3.1.10"]
```

ルーター間は OSPF area 0（hello 1秒 / dead 3秒、コストは全区間10）。ゲートウェイは各セグメントの `.1`。

## 2. テンプレートの準備（初回のみ）

GNS3 の `Edit > Preferences > Docker containers > New` で次の2つを登録する。実行先は GNS3 VM。
イメージは Docker Hub から取得するため、GNS3 VM にインターネット接続が必要。

| テンプレート名 | イメージ | Adapters | Start command | Console type |
|---|---|---|---|---|
| `video-host` | `alfg/nginx-rtmp:latest` | 1 | `/bin/sh` | telnet |
| `webterm` | `gns3/webterm:latest` | 1 | （空欄） | vnc |

`gns3lab_templates.yml` に役割名を追加する。`ios-router` は c3725（slot1 / slot2 に NM-1FE-TX）を使う。

```yaml
  ios-router: c3725
  video-host: video-host
  web-client: webterm
```

## 3. デプロイとIP設定

```
gns3lab deploy examples/video_streaming_topology.yml
```

ルーターの設定は自動で入る。Docker ノードは各コンソールで次を実行する。

```sh
# SV1
ip addr add 10.1.1.10/24 dev eth0; ip link set eth0 up; ip route add default via 10.1.1.1
# CL1
ip addr add 10.2.1.10/24 dev eth0; ip link set eth0 up; ip route add default via 10.2.1.1
# CL2
ip addr add 10.3.1.10/24 dev eth0; ip link set eth0 up; ip route add default via 10.3.1.1
```

この設定はノードを再起動すると消える。残したい場合と WEB1 は、ノードを停止し、GNS3 の
`Configure > Edit network configuration` に次を書いて起動する（アドレスはノードごとに変更）。

```
auto eth0
iface eth0 inet static
    address 10.2.2.10
    netmask 255.255.255.0
    gateway 10.2.2.1
```

CL1 と CL2 から `ping 10.1.1.10` が通れば準備完了。

## 4. 配信サーバーの起動（SV1）

```sh
# テスト動画を作る (60秒、約300kbps、画面に経過時間が出る)
ffmpeg -f lavfi -i testsrc2=size=426x240:rate=15 -f lavfi -i sine=frequency=440 -t 60 \
  -c:v libx264 -pix_fmt yuv420p -profile:v baseline -b:v 250k -maxrate 250k -bufsize 250k -g 30 \
  -c:a aac -b:a 48k -movflags +faststart /www/static/test.mp4

# ブラウザ用の WebM を作る (WEB1 の Firefox は H.264 の MP4 を再生できない)
ffmpeg -i /www/static/test.mp4 -c:v libvpx -deadline realtime -cpu-used 4 \
  -b:v 250k -maxrate 300k -bufsize 300k -g 30 -c:a libopus -b:a 48k /www/static/test.webm

# HTTP / HLS / RTMP サーバーを起動 (mime.types を足さないと動画が text/plain で送られる)
sed 's/^http {/http { include mime.types;/' /etc/nginx/nginx.conf.template \
  | envsubst '$HTTP_PORT $HTTPS_PORT $RTMP_PORT' > /etc/nginx/nginx.conf
nginx > /tmp/nginx.log 2>&1 &
```

手持ちの動画を使う場合は、同じ要領で300kbps程度に変換して置く。

## 5. テスト

### 5.1 ブラウザ再生（HTTP）

WEB1 のコンソールを開き、Firefox で `http://10.1.1.10/test.webm` を再生する。
VNC コンソールは 5900 番台のポートを使うため、手元のPCから GNS3 VM への通信許可が必要。

### 5.2 ライブ配信（HLS / RTMP、ユニキャスト）

```sh
# SV1: ループ再生しながら配信
ffmpeg -nostdin -re -stream_loop -1 -i /www/static/test.mp4 -c copy -f flv \
  rtmp://127.0.0.1/hls/test > /tmp/live.log 2>&1 &

# CL1 / CL2: 15秒ほど待ってから視聴 (q で終了)
ffmpeg -i http://10.1.1.10/live/test/index.m3u8 -f null -    # HLS
ffmpeg -i rtmp://10.1.1.10/hls/test -f null -                # RTMP
```

`speed=` が 1x 以上で進み続ければ、途切れずに受信できている。

### 5.3 マルチキャスト配信

```sh
# CL1 / CL2: 先に受信を開始
ffmpeg -i "udp://239.1.1.1:5000" -f null -

# SV1: 送信 (ttl を省くと環境により途中で破棄されるため明示する)
ffmpeg -nostdin -re -stream_loop -1 -i /www/static/test.mp4 -c copy -f mpegts \
  "udp://239.1.1.1:5000?ttl=16&pkt_size=1316" > /tmp/mcast.log 2>&1 &
```

ルーターでの確認:

```
show ip pim neighbor
show ip igmp groups            ! R2 / R3 に 239.1.1.1 が出る
show ip mroute 239.1.1.1       ! R1 の出力IFに視聴者のいる方向だけが出る
show ip mroute 239.1.1.1 count
```

## 6. 比較・障害試験

| 試験 | 操作 | 見るところ |
|---|---|---|
| 帯域の比較 | CL1 と CL2 で同時に視聴 | R1 `show interfaces FastEthernet0/0` の input rate。ユニキャストは約2本分、マルチキャストは1本分（IFに `load-interval 30` を入れると見やすい）。片方の試験中はもう片方の視聴・送信を止める |
| 経路障害 | R1 の FastEthernet0/1 を `shutdown` | CL1 の映像が R3 経由で再開するまでの時間 |
| パケットロス | GNS3 でリンクを右クリック > Packet filters で損失率を設定 | マルチキャスト（UDP）は `Continuity check failed` やデコードエラー、HLS（TCP）は遅延や停止 |

## 7. 検証結果

| 項目 | 結果 |
|---|---|
| HLS / RTMP（CL1 と CL2 で同時視聴） | 1x 以上で受信、エラーなし |
| マルチキャスト（同上） | 1x 以上で受信、破損なし |
| R1 Fa0/0 の入力（視聴者2台） | RTMP 648 kbps / マルチキャスト 362 kbps |
| R1-R2 断（マルチキャスト視聴中） | CL1 の受信が約5〜6秒停止し、R3 経由で復帰 |
| WEB1 の Firefox（WebM） | 約26秒再生してコマ落ち0（ヘッドレスで確認） |
| 1Mbps の動画（参考） | 2台同時では HLS 0.36x、RTMP 0.55〜0.68x と追いつかず、マルチキャストも破損 |

## 8. 注意

- c3725（Dynamips）の転送能力は、2台同時のHTTPダウンロードで合計約1.1Mbpsだった。性能測定や高画質の配信には向かない。
- WEB1 はマルチキャストの対象外（ブラウザは UDP マルチキャストを再生できない）。
- `/www/static` や `/tmp` に作ったファイルは、ノードを削除すると消える。

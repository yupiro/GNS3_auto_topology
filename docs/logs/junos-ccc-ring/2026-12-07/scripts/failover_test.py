"""junos_ccc_ring_lab 障害試験。各ノードのコンソール出力をタイムスタンプ付きでログに残す。

usage: python failover_test.py <logdir> [A] [B] [V] [C]
  A: SW2-SW3間リンク断  B: CCC疑似回線断  V: コア冗長化(P1)の状態確認  C: コア主経路(PE1-PE2)断
  C は GNS3 API でリンクを suspend するため、リポジトリ直下(gns3lab_config.yml のある場所)で実行する。
"""
import os
import re
import sys
import threading
import time
from datetime import datetime

sys.path.insert(0, r"C:\Users\yupir\Desktop\GNS3_auto_topology\src")
from gns3lab.console import MiniTelnet  # noqa: E402

HOST = "10.13.3.65"
PORTS = {"SW1": 5003, "SW2": 5004, "SW3": 5002, "PE1": 5005, "PE2": 5007, "P1": 5000}
PROJECT_ID = "6c3ca5df-9c54-4d65-a08a-9e5d83abb104"
PROMPT = re.compile(r"(\S+[#>]) ?$")
LOGDIR = sys.argv[1]
os.makedirs(LOGDIR, exist_ok=True)


def now():
    return datetime.now().strftime("%H:%M:%S")


class Log:
    def __init__(self, path):
        self.f = open(path, "w", encoding="utf-8", newline="\n")
        self.lock = threading.Lock()

    def write(self, text):
        with self.lock:
            self.f.write(text.replace("\r", ""))
            self.f.flush()

    def step(self, title):
        self.write(f"\n{'=' * 78}\n[{now()}] ### {title}\n{'=' * 78}\n")
        print(f"[{now()}] {title}", flush=True)


class Node:
    def __init__(self, name, log):
        self.name, self.log = name, log
        self.t = MiniTelnet(HOST, PORTS[name])
        self.t.write_line("")
        self._wait(10)
        if name.startswith("P"):  # PE1/PE2/P1 (Junos)
            # 長いコマンドが80桁で折り返され、エコーの途中で早抜けするのを防ぐ(セッション限りの設定)
            self.cmd("set cli screen-width 1024", quiet=True)

    def _wait(self, timeout, until=None, echo=None):
        """echo(送信したコマンド)が見えた後、until があればそれも見えた後の
        プロンプトまで読む。接続時に残っていた古いプロンプトで早抜けしないため。"""
        deadline = time.time() + timeout
        seen = ""
        while time.time() < deadline:
            _, chunk = self.t.expect(["#", ">"], 1)
            seen += chunk
            body = seen
            if echo:
                idx = seen.find(echo)
                if idx < 0:
                    continue
                body = seen[idx + len(echo):]
            if until:
                idx = body.find(until)
                if idx < 0:
                    continue
                body = body[idx + len(until):]
            tail = body.rstrip("\r\n")
            last = tail.splitlines()[-1] if tail else ""
            if PROMPT.search(last):
                return seen
        return seen

    def cmd(self, line, timeout=30, until=None, quiet=False):
        self.t.write_line(line)
        out = self._wait(timeout, until, echo=line[:25])
        if not quiet:
            self.log.write(f"\n--- [{now()}] {self.name}: {line}\n{out.strip()}\n")
        return out

    def close(self):
        self.t.close()


def ping_loop(src, target, seconds, path, stop_evt):
    """1秒ごとに1発pingし、時刻と結果(!/.)を記録する。"""
    n = Node(src, Log(os.devnull))
    lines = [f"# {src} -> {target}  1秒ごとに ping {target} repeat 1 timeout 1\n# time      result\n"]
    end = time.time() + seconds
    try:
        while time.time() < end and not stop_evt.is_set():
            t0 = time.time()
            out = n.cmd(f"ping {target} repeat 1 timeout 1", timeout=5, quiet=True)
            m = re.search(r"Success rate is (\d+) percent", out)
            ok = m and m.group(1) == "100"
            lines.append(f"{now()}  {'!' if ok else '.'}  {'OK' if ok else 'LOST'}\n")
            time.sleep(max(0, 1 - (time.time() - t0)))
    finally:
        n.close()
    lost = sum(1 for l in lines if l.rstrip().endswith("LOST"))
    total = len(lines) - 1
    lines.append(f"# total={total} ok={total - lost} lost={lost}\n")
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.writelines(lines)
    return total, lost


def snapshot(log, title, nodes):
    log.step(title)
    for name, cmds in nodes:
        n = Node(name, log)
        try:
            for c in cmds:
                n.cmd(c)
        finally:
            n.close()


SW_STP = "show spanning-tree vlan 10 | begin Interface"
PE_PW = "show l2circuit connections | no-more"
PE_CNT = "show interfaces ge-0/0/0 extensive | match \"Input  packets|Output packets\" | no-more"


def run_ping_with_action(ping_src, target, seconds, ping_path, action, delay):
    stop = threading.Event()
    result = {}
    th = threading.Thread(target=lambda: result.update(r=ping_loop(ping_src, target, seconds, ping_path, stop)))
    th.start()
    time.sleep(delay)
    action()
    th.join()
    return result["r"]


def test_a():
    log = Log(os.path.join(LOGDIR, "testA_sw2-sw3-link-failure.log"))
    log.write(f"試験A: SW2-SW3間リンク断 (SW2 Ethernet1/0 shutdown)  実施日 {datetime.now():%Y-%m-%d}\n")
    snapshot(log, "A-1 事前状態", [("SW2", [SW_STP]), ("PE1", [PE_PW, PE_CNT])])

    def shut():
        log.step("A-2 SW2 Ethernet1/0 を shutdown")
        n = Node("SW2", log)
        for c in ["configure terminal", "interface Ethernet1/0", "shutdown", "end"]:
            n.cmd(c)
        n.close()

    log.step("A-2 SW3→SW2(192.168.10.2) 連続ping開始 (60秒) / 10秒後に障害発生")
    total, lost = run_ping_with_action("SW3", "192.168.10.2", 60,
                                       os.path.join(LOGDIR, "testA_ping_SW3-to-SW2.log"), shut, 10)
    log.write(f"\n連続ping結果: total={total} lost={lost}  (詳細: testA_ping_SW3-to-SW2.log)\n")
    snapshot(log, "A-3 障害中の状態", [("SW2", [SW_STP, "show cdp neighbors"]), ("SW1", [SW_STP]),
                                       ("PE1", [PE_PW, PE_CNT])])

    def noshut():
        log.step("A-4 SW2 Ethernet1/0 を no shutdown (復旧)")
        n = Node("SW2", log)
        for c in ["configure terminal", "interface Ethernet1/0", "no shutdown", "end"]:
            n.cmd(c)
        n.close()

    log.step("A-4 SW3→SW2 連続ping開始 (60秒) / 10秒後に復旧")
    total2, lost2 = run_ping_with_action("SW3", "192.168.10.2", 60,
                                         os.path.join(LOGDIR, "testA_ping_SW3-to-SW2_restore.log"), noshut, 10)
    log.write(f"\n連続ping結果: total={total2} lost={lost2}  (詳細: testA_ping_SW3-to-SW2_restore.log)\n")
    snapshot(log, "A-5 復旧後の状態", [("SW2", [SW_STP])])
    return (total, lost), (total2, lost2)


def test_b():
    log = Log(os.path.join(LOGDIR, "testB_pseudowire-down.log"))
    log.write(f"試験B: CCC疑似回線断 (PE1 deactivate protocols l2circuit)  実施日 {datetime.now():%Y-%m-%d}\n")
    snapshot(log, "B-1 事前状態", [("PE2", [PE_PW]), ("SW2", [SW_STP])])

    def pw_down():
        log.step("B-2 PE1 で deactivate protocols l2circuit → commit")
        n = Node("PE1", log)
        n.cmd("configure")
        n.cmd("deactivate protocols l2circuit")
        n.cmd("commit and-quit", timeout=120, until="Exiting configuration mode")
        n.close()

    log.step("B-2 SW1→SW2(192.168.10.2) 連続ping開始 (60秒) / 10秒後に疑似回線断")
    total, lost = run_ping_with_action("SW1", "192.168.10.2", 60,
                                       os.path.join(LOGDIR, "testB_ping_SW1-to-SW2.log"), pw_down, 10)
    log.write(f"\n連続ping結果: total={total} lost={lost}  (詳細: testB_ping_SW1-to-SW2.log)\n")
    snapshot(log, "B-3 疑似回線断中の状態", [("PE2", [PE_PW]), ("SW2", [SW_STP]),
                                             ("SW1", [SW_STP, "show cdp neighbors"])])

    def pw_up():
        log.step("B-4 PE1 で activate protocols l2circuit → commit (復旧)")
        n = Node("PE1", log)
        n.cmd("configure")
        n.cmd("activate protocols l2circuit")
        n.cmd("commit and-quit", timeout=120, until="Exiting configuration mode")
        n.close()

    log.step("B-4 SW1→SW2 連続ping開始 (60秒) / 10秒後に復旧")
    total2, lost2 = run_ping_with_action("SW1", "192.168.10.2", 60,
                                         os.path.join(LOGDIR, "testB_ping_SW1-to-SW2_restore.log"), pw_up, 10)
    log.write(f"\n連続ping結果: total={total2} lost={lost2}  (詳細: testB_ping_SW1-to-SW2_restore.log)\n")
    time.sleep(10)
    snapshot(log, "B-5 復旧後の状態", [("PE1", [PE_PW]), ("PE2", [PE_PW]), ("SW2", [SW_STP]),
                                       ("SW1", ["show cdp neighbors"])])
    return (total, lost), (total2, lost2)


def link_suspend(a, b, suspend):
    """GNS3 API でリンクを suspend する(パケットは破棄されるが両端のキャリアは Up のまま。
    伝送路途中での断に相当し、BFD/OSPF のタイマーで検知される)。a, b は (ノード名, adapter)。"""
    import requests
    from gns3lab.config import load_config
    base, auth = load_config()
    url = f"{base}/projects/{PROJECT_ID}"
    ids = {n["node_id"]: n["name"] for n in requests.get(f"{url}/nodes", auth=auth).json()}
    for ln in requests.get(f"{url}/links", auth=auth).json():
        ends = {(ids[e["node_id"]], e["adapter_number"]) for e in ln["nodes"]}
        if ends == {a, b}:
            r = requests.put(f"{url}/links/{ln['link_id']}", json={"suspend": suspend}, auth=auth)
            r.raise_for_status()
            return ln["link_id"]
    raise RuntimeError(f"link not found: {a} - {b}")


PE_CORE = ["show ospf neighbor", "show bfd session", "show ldp session",
           "show route table inet.3", PE_PW]
P_CORE = ["show ospf neighbor", "show bfd session", "show ldp session", "show route table mpls.0 | no-more"]
PE1_RT = ["show route 2.2.2.2 table inet.3", PE_PW,
          "show interfaces ge-0/0/2 extensive | match \"Input  packets|Output packets\" | no-more"]


def verify():
    log = Log(os.path.join(LOGDIR, "11_core-redundancy_verify.log"))
    log.write(f"MPLSコア冗長化 (P1追加) 投入後の状態確認  実施日 {datetime.now():%Y-%m-%d}\n")
    snapshot(log, "V-1 PE1", [("PE1", PE_CORE + ["show route 2.2.2.2 table inet.0"])])
    snapshot(log, "V-2 PE2", [("PE2", PE_CORE + ["show route 1.1.1.1 table inet.0"])])
    snapshot(log, "V-3 P1", [("P1", P_CORE)])


def sw2_ring_port(log, title, shut):
    log.step(title)
    n = Node("SW2", log)
    for c in ["configure terminal", "interface Ethernet1/0", "shutdown" if shut else "no shutdown", "end"]:
        n.cmd(c)
    n.close()
    time.sleep(10)


def test_c():
    log = Log(os.path.join(LOGDIR, "testC_core-primary-link-failure.log"))
    log.write(f"試験C: MPLSコア主経路断 (PE1-PE2間リンクを GNS3 で suspend)  実施日 {datetime.now():%Y-%m-%d}\n"
              "前提: SW2 Ethernet1/0 を shutdown し、SW3-SW2 間の通信を CCC 経由に寄せた状態で実施する\n")
    core = (("PE1", 2), ("PE2", 2))

    sw2_ring_port(log, "C-0 SW2 Ethernet1/0 を shutdown (通信を CCC 経由に寄せる)", True)
    snapshot(log, "C-1 事前状態", [("SW2", [SW_STP]),
                                   ("PE1", ["show ospf neighbor", "show bfd session"] + PE1_RT)])

    def cut():
        log.step("C-2 PE1-PE2 間リンク (PE1 ge-0/0/1 - PE2 ge-0/0/1) を suspend")
        log.write(f"link_id={link_suspend(*core, True)} suspend=True\n")

    log.step("C-2 SW3→SW2(192.168.10.2) 連続ping開始 (60秒) / 10秒後にコア主経路断")
    total, lost = run_ping_with_action("SW3", "192.168.10.2", 60,
                                       os.path.join(LOGDIR, "testC_ping_SW3-to-SW2.log"), cut, 10)
    log.write(f"\n連続ping結果: total={total} lost={lost}  (詳細: testC_ping_SW3-to-SW2.log)\n")
    snapshot(log, "C-3 主経路断中の状態", [("PE1", ["show ospf neighbor", "show bfd session"] + PE1_RT),
                                         ("PE2", [PE_PW]),
                                         ("P1", ["show ospf neighbor", "show route table mpls.0 | no-more"]),
                                         ("SW2", [SW_STP])])

    def heal():
        log.step("C-4 PE1-PE2 間リンクの suspend を解除 (復旧)")
        log.write(f"link_id={link_suspend(*core, False)} suspend=False\n")

    log.step("C-4 SW3→SW2 連続ping開始 (60秒) / 10秒後に復旧")
    total2, lost2 = run_ping_with_action("SW3", "192.168.10.2", 60,
                                         os.path.join(LOGDIR, "testC_ping_SW3-to-SW2_restore.log"), heal, 10)
    log.write(f"\n連続ping結果: total={total2} lost={lost2}  (詳細: testC_ping_SW3-to-SW2_restore.log)\n")
    snapshot(log, "C-5 復旧後の状態", [("PE1", ["show ospf neighbor", "show bfd session"] + PE1_RT),
                                       ("PE2", [PE_PW])])

    sw2_ring_port(log, "C-6 SW2 Ethernet1/0 を no shutdown (平常時に戻す)", False)
    snapshot(log, "C-7 平常時に戻した後の状態", [("SW2", [SW_STP])])
    return (total, lost), (total2, lost2)


if __name__ == "__main__":
    which = sys.argv[2:] or ["A", "B"]
    if "A" in which:
        print("A:", test_a())
    if "B" in which:
        print("B:", test_b())
    if "V" in which:
        verify()
    if "C" in which:
        print("C:", test_c())

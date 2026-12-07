"""MPLSコア冗長化(P1追加)の設定を P1/PE1/PE2 のコンソールへ1行ずつ投入する。

投入内容はトポロジーYAMLの config: (set形式) をそのまま使う。既存行の再 set は差分にならないため、
PE1/PE2 は追加分(ge-0/0/2, OSPF metric/BFD, mpls/ldp)だけが差分になる。
commit 前に `show | compare` を記録し、`commit check` が通った場合のみ commit する。

usage: python push_core.py <topology.yml> <logfile> [P1] [PE1] [PE2]
"""
import re
import sys
import time
from datetime import datetime

import yaml

sys.path.insert(0, r"C:\Users\yupir\Desktop\GNS3_auto_topology\src")
from gns3lab.console import MiniTelnet  # noqa: E402

HOST = "10.13.3.65"
PORTS = {"PE1": 5005, "PE2": 5007, "P1": 5000}
PW = "Juniper123"
TOPO, LOGFILE = sys.argv[1], sys.argv[2]
NODES = sys.argv[3:] or ["P1", "PE1", "PE2"]
# Junos の運用/設定モード (root> / root@P1#)、シェル (root@:~ #)、ログイン。
# `show | compare` 出力行末の "# SECRET-DATA" 等を誤検知しないよう行全体で判定する。
PROMPT = re.compile(r"^([\w.\-]+(@[\w.\-:~]*)? ?[#>%]|login:|Password:) ?$")

logf = open(LOGFILE, "a", encoding="utf-8", newline="\n")


def log(text):
    logf.write(text.replace("\r", ""))
    logf.flush()


def now():
    return datetime.now().strftime("%H:%M:%S")


class Con:
    def __init__(self, name):
        self.name = name
        self.t = MiniTelnet(HOST, PORTS[name])

    def read(self, timeout, echo=None):
        """echo が見えた後のプロンプトまで読み、(全出力, 最終行) を返す。"""
        deadline = time.time() + timeout
        seen = ""
        while time.time() < deadline:
            _, chunk = self.t.expect(["#", ">", "%", "login:", "Password:"], 1)
            seen += chunk
            body = seen
            if echo:
                i = seen.find(echo)
                if i < 0:
                    continue
                body = seen[i + len(echo):]
            tail = body.rstrip("\r\n")
            last = tail.splitlines()[-1].strip() if tail else ""
            if PROMPT.search(last):
                return seen, last
        return seen, ""

    def send(self, line, timeout=30, secret=False):
        self.t.write_line(line)
        out, last = self.read(timeout, echo=None if secret or not line else line[:25])
        log(f"\n--- [{now()}] {self.name}: {'********' if secret else line}\n{out.strip()}\n")
        return out, last

    def to_cli(self):
        """どの状態(login/パスワード/シェル/設定モード)からでも運用モード(>)にする。"""
        out, last = self.send("", timeout=10)
        for _ in range(6):
            if last.endswith("login:"):
                out, last = self.send("root", timeout=20)
            elif last.endswith("Password:"):
                out, last = self.send(PW, timeout=30, secret=True)
            elif last.endswith("%") or (last.endswith("#") and ":~" in last):
                out, last = self.send("cli", timeout=30)
            elif last.endswith("#"):
                out, last = self.send("exit configuration-mode", timeout=20)
            elif last.endswith(">"):
                return
            else:
                out, last = self.send("", timeout=10)
        raise RuntimeError(f"{self.name}: CLIに入れません (last={last!r})")


def push(name, lines):
    c = Con(name)
    try:
        log(f"\n{'=' * 78}\n[{now()}] ### {name} ({HOST}:{PORTS[name]})\n{'=' * 78}\n")
        c.to_cli()
        c.send("set cli screen-width 1024")
        c.send("configure")
        errors = []
        for l in lines:
            out, _ = c.send(l)
            if "error" in out.lower() or "syntax" in out.lower():
                errors.append(l)
        c.send("show | compare | no-more", timeout=30)
        out, _ = c.send("commit check", timeout=120)
        if errors or "configuration check succeeds" not in out:
            log(f"\n!!! {name}: 投入エラー/commit check 失敗のため commit しない: {errors}\n")
            c.send("rollback 0")
            c.send("exit configuration-mode")
            return False
        out, _ = c.send("commit and-quit", timeout=180)
        if "commit complete" not in out:
            # and-quit のエコー後に出力が遅れることがあるので追加で読む
            more, _ = c.read(60)
            log(more)
            out += more
        ok = "commit complete" in out
        log(f"\n>>> {name}: commit {'OK' if ok else 'NG'}\n")
        return ok
    finally:
        c.t.close()


if __name__ == "__main__":
    topo = yaml.safe_load(open(TOPO, encoding="utf-8"))
    log(f"MPLSコア冗長化 (P1追加) 設定投入  実施日 {datetime.now():%Y-%m-%d}\n"
        f"投入元: examples/junos_ccc_ring_topology.yml の config:\n")
    for n in NODES:
        lines = [l for l in topo["nodes"][n]["config"].splitlines() if l.strip() and l.strip() != "commit"]
        print(f"[{now()}] {n}: {len(lines)} lines", flush=True)
        print(f"[{now()}] {n}: commit {'OK' if push(n, lines) else 'NG'}", flush=True)

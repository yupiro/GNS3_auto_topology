"""junos_ccc_ring_lab の修正コンフィグを各ノードのコンソールへ1行ずつ投入する。"""
import re
import sys
import time

sys.path.insert(0, r"C:\Users\yupir\Desktop\GNS3_auto_topology\src")
from gns3lab.console import MiniTelnet  # noqa: E402

HOST = "10.13.3.65"
PROMPT = re.compile(r"(\S+[#>%]) ?$")
JUNOS_PW = "Juniper123"

SW_RING = [
    "default interface Ethernet0/1",
    "interface Ethernet1/0",
    " description to-{peer}",
    " switchport trunk encapsulation dot1q",
    " switchport trunk allowed vlan 10",
    " switchport mode trunk",
    " no shutdown",
]

TARGETS = {
    "SW1": (5003, "ios", ["vlan 10", "exit"] + [l.format(peer="SW3") for l in SW_RING]),
    "SW2": (5004, "ios", ["vlan 10", "exit"] + [l.format(peer="SW3") for l in SW_RING]),
    "SW3": (5002, "ios", ["vlan 10", "exit", "default interface Ethernet0/1",
                          "interface Ethernet0/0", " description to-SW1", " switchport mode trunk",
                          "interface Ethernet1/0", " description to-SW2",
                          " switchport trunk encapsulation dot1q", " switchport trunk allowed vlan 10",
                          " switchport mode trunk", " no shutdown"]),
    "PE1": (5005, "junos", ["set protocols ospf area 0.0.0.0 interface ge-0/0/1.0 interface-type p2p"]),
}


def wait_prompt(t, timeout=20):
    """プロンプト(行末が # > % など)が出るまで読む。"""
    deadline = time.time() + timeout
    seen = ""
    while time.time() < deadline:
        m, chunk = t.expect(["#", ">", "%", "login:", "Password:", "RETURN"], 1)
        seen += chunk
        tail = seen.rstrip("\r\n")
        last = tail.splitlines()[-1] if tail else ""
        if PROMPT.search(last) or last.endswith(("login:", "Password:")) or "RETURN" in last:
            return seen, last
    return seen, ""


def send(t, line, timeout=20):
    t.write_line(line)
    out, last = wait_prompt(t, timeout)
    return out


def run_ios(name, port, lines):
    t = MiniTelnet(HOST, port)
    log = ""
    try:
        t.write_line("")
        out, last = wait_prompt(t)
        log += out
        log += send(t, "end")
        log += send(t, "terminal length 0")
        log += send(t, "configure terminal")
        for l in lines:
            log += send(t, l)
        log += send(t, "end")
        log += send(t, "write memory", timeout=30)
        for cmd in ["show vlan brief", "show interfaces trunk", "show spanning-tree vlan 10"]:
            log += send(t, cmd, timeout=30)
    finally:
        t.close()
    return log


def run_junos(name, port, lines):
    t = MiniTelnet(HOST, port)
    log = ""
    try:
        t.write_line("")
        out, last = wait_prompt(t)
        log += out
        if last.endswith("login:"):
            log += send(t, "root")
            log += send(t, JUNOS_PW, timeout=30)
            out, last = wait_prompt(t, 5)
            log += out
        if last.endswith("%") or ":~ #" in last or last.endswith(":~ #"):
            log += send(t, "cli", timeout=30)
        if last.endswith("#") and "@" in last and ":~" not in last:
            log += send(t, "exit configuration-mode")
        log += send(t, "configure")
        for l in lines:
            log += send(t, l)
        log += send(t, "show | compare")
        log += send(t, "commit and-quit", timeout=90)
    finally:
        t.close()
    return log


def verify_junos(port):
    t = MiniTelnet(HOST, port)
    log = ""
    try:
        t.write_line("")
        log += wait_prompt(t)[0]
        for cmd in ["show ospf neighbor", "show route 2.2.2.2", "show route 1.1.1.1", "show ldp session",
                    "show l2circuit connections"]:
            log += send(t, cmd + " | no-more", timeout=30)
    finally:
        t.close()
    return log


if __name__ == "__main__":
    which = sys.argv[1:] or list(TARGETS)
    for name in which:
        if name.startswith("verify-"):
            port = TARGETS[name[7:]][0]
            print(f"===== {name} =====")
            print(verify_junos(port))
            continue
        port, kind, lines = TARGETS[name]
        print(f"===== {name} ({HOST}:{port}) =====")
        print(run_ios(name, port, lines) if kind == "ios" else run_junos(name, port, lines))

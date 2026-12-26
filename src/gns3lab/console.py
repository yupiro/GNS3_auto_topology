"""ノード起動後にコンソール (telnet) 経由でCLI設定を自動投入/取得するための最小限のクライアント。

GNS3のREST APIには dynamips/IOU などのCLI型ノードに設定を流し込む(取り出す)専用エンドポイントが
存在しないため、実機と同じくコンソールに接続してコマンドを打鍵する方式で代替する。
タイミング依存のexpectスクリプトであり、全ての機種・全ての状況を保証するものではない。
"""

import re
import socket
import time
from contextlib import contextmanager
from urllib.parse import urlparse

IAC = 0xFF
DONT = 0xFE
DO = 0xFD
WONT = 0xFC
WILL = 0xFB
SB = 0xFA
SE = 0xF0

IOS_BOOT_TIMEOUT = 180
CONNECT_TIMEOUT = 10

# SONiC-VSは多数のdockerコンテナ(swss/syncd/bgp/teamd等)が起動してから
# ログインプロンプトが出るため、IOS系より長めに待つ。
SONIC_BOOT_TIMEOUT = 300
SONIC_DEFAULT_USERNAME = "admin"
SONIC_DEFAULT_PASSWORD = "YourPaSsWoRd"


class ConsoleError(RuntimeError):
    pass


class LogUnavailable(ConsoleError):
    """装置には接続できたが、取得できるログが無い。"""


class MiniTelnet:
    """telnetオプション折衝の最低限だけを処理する簡易telnetクライアント。

    標準ライブラリの telnetlib は Python 3.13 で削除されたため使用しない。
    """

    def __init__(self, host, port, timeout=CONNECT_TIMEOUT):
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.sock.settimeout(1)

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass

    def write(self, text):
        self.sock.sendall(text.encode("utf-8", errors="replace"))

    def write_line(self, text):
        self.write(text + "\r\n")

    def _strip_iac(self, data):
        out = bytearray()
        i = 0
        n = len(data)
        while i < n:
            b = data[i]
            if b == IAC and i + 1 < n:
                cmd = data[i + 1]
                if cmd in (DO, DONT, WILL, WONT) and i + 2 < n:
                    opt = data[i + 2]
                    reply = WONT if cmd == DO else (DONT if cmd == WILL else None)
                    if reply is not None:
                        try:
                            self.sock.sendall(bytes([IAC, reply, opt]))
                        except OSError:
                            pass
                    i += 3
                    continue
                if cmd == SB:
                    end = data.find(bytes([IAC, SE]), i)
                    i = end + 2 if end != -1 else n
                    continue
                i += 2
                continue
            out.append(b)
            i += 1
        return bytes(out)

    def expect(self, patterns, timeout):
        """いずれかの patterns が現れるまで読み続ける。(一致した文字列 or None, 受信内容)"""
        deadline = time.time() + timeout
        seen = ""
        while time.time() < deadline:
            try:
                chunk = self.sock.recv(4096)
            except socket.timeout:
                continue
            except OSError:
                break
            if not chunk:
                break
            seen += self._strip_iac(chunk).decode("utf-8", errors="replace")
            for p in patterns:
                if p in seen:
                    return p, seen
        return None, seen


def get_console_host(base, node):
    console_host = node.get("console_host")
    if console_host and console_host not in ("0.0.0.0", "::", ""):
        return console_host
    return urlparse(base).hostname


def push_node_config(base, node, node_def, config_text):
    host = get_console_host(base, node)
    port = node.get("console")
    if not host or not port:
        raise ConsoleError("console のホスト/ポートが取得できません")

    node_type = node.get("node_type", "")
    platform = node_def.get("platform")
    if node_type in ("dynamips", "iou"):
        _push_ios_config(host, port, config_text, node_def.get("enable_password"))
    elif node_type == "vpcs":
        _push_vpcs_config(host, port, config_text)
    elif node_type == "qemu" and platform == "sonic":
        _push_sonic_vtysh_config(
            host,
            port,
            config_text,
            username=node_def.get("username"),
            password=node_def.get("password"),
        )
    else:
        raise ConsoleError(f"node_type={node_type!r} の自動設定投入には未対応です")


def _push_ios_config(host, port, config_text, enable_password=None):
    tn = MiniTelnet(host, port)
    try:
        deadline = time.time() + IOS_BOOT_TIMEOUT
        ready = False
        while time.time() < deadline and not ready:
            pattern, _ = tn.expect(["[yes/no]:", "Press RETURN", ">", "#"], timeout=5)
            if pattern is None:
                tn.write("\r\n")
            elif pattern == "[yes/no]:":
                tn.write_line("no")
            elif pattern == "Press RETURN":
                tn.write("\r\n")
            else:
                ready = True
        if not ready:
            raise ConsoleError("起動プロンプトを検出できませんでした (タイムアウト)")

        tn.write_line("enable")
        pattern, _ = tn.expect(["Password:", "#"], timeout=5)
        if pattern == "Password:":
            if not enable_password:
                raise ConsoleError(
                    "enable パスワードを要求されましたが node の enable_password が未設定です"
                )
            tn.write_line(enable_password)
            pattern, _ = tn.expect(["#"], timeout=5)
            if pattern is None:
                raise ConsoleError("enable に失敗しました (パスワード相違の可能性)")

        tn.write_line("terminal length 0")
        tn.expect(["#"], timeout=5)

        tn.write_line("configure terminal")
        pattern, _ = tn.expect(["(config)#"], timeout=5)
        if pattern is None:
            raise ConsoleError("configure terminal に入れませんでした")

        for line in config_text.splitlines():
            line = line.strip()
            if not line or line.startswith("!"):
                continue
            tn.write_line(line)
            time.sleep(0.15)

        tn.write_line("end")
        tn.expect(["#"], timeout=5)
        tn.write_line("write memory")
        tn.expect(["[OK]", "#"], timeout=15)
    finally:
        tn.close()


def _push_sonic_vtysh_config(host, port, config_text, username=None, password=None):
    """SONiC-VSへ、vtysh(FRR)経由でルーティング設定を投入する。

    SONiCはIOSと違い「ログイン→bashシェル」のモデルのため、まずlogin/Passwordの
    プロンプトを検出してログインし、その後 `vtysh` に入って Cisco ライクな構文で
    configure terminal ... end という流れで投入する。

    対応範囲は vtysh (FRR) が扱うルーティング設定 (router bgp/ospf, ip route,
    route-map 等) のみ。インターフェースIPやVLANなどSONiC本体の config_db 側の
    設定は対象外 (`sudo config ...` を使うか、GNS3コンソールから手動投入する)。
    """
    username = username or SONIC_DEFAULT_USERNAME
    password = password or SONIC_DEFAULT_PASSWORD

    tn = MiniTelnet(host, port)
    try:
        deadline = time.time() + SONIC_BOOT_TIMEOUT
        shell_ready = False
        while time.time() < deadline and not shell_ready:
            pattern, _ = tn.expect(["login:", "Password:", "$ "], timeout=5)
            if pattern is None:
                tn.write("\r\n")
            elif pattern == "login:":
                tn.write_line(username)
            elif pattern == "Password:":
                tn.write_line(password)
            else:
                shell_ready = True
        if not shell_ready:
            raise ConsoleError("ログインプロンプト(bashシェル)を検出できませんでした (タイムアウト)")

        tn.write_line("vtysh")
        pattern, _ = tn.expect(["#"], timeout=15)
        if pattern is None:
            raise ConsoleError("vtysh の起動に失敗しました")

        tn.write_line("configure terminal")
        pattern, _ = tn.expect(["(config)#"], timeout=5)
        if pattern is None:
            raise ConsoleError("vtysh の configure terminal に入れませんでした")

        for line in config_text.splitlines():
            line = line.strip()
            if not line or line.startswith("!"):
                continue
            tn.write_line(line)
            time.sleep(0.15)

        tn.write_line("end")
        tn.expect(["#"], timeout=5)
        tn.write_line("write memory")
        tn.expect(["#"], timeout=15)
        tn.write_line("exit")
        tn.expect(["$"], timeout=5)
    finally:
        tn.close()


def _push_vpcs_config(host, port, config_text):
    tn = MiniTelnet(host, port)
    try:
        tn.expect([">"], timeout=15)
        for line in config_text.splitlines():
            line = line.strip()
            if not line:
                continue
            tn.write_line(line)
            time.sleep(0.2)
    finally:
        tn.close()


# ---------------------------------------------------------------------------
# 起動中ノードからのコンフィグ/状態取得 (gns3lab backup)
# ---------------------------------------------------------------------------

FETCH_PROMPT_TIMEOUT = 30
FETCH_OUTPUT_TIMEOUT = 120
JUNOS_DEFAULT_USERNAME = "root"

# テンプレート名から取得方式を推定するためのキーワード
_JUNOS_RE = re.compile(r"junos|vsrx|vmx|vqfx|vex\b|srx|crpd", re.IGNORECASE)
_SONIC_RE = re.compile(r"sonic", re.IGNORECASE)
_QEMU_IOS_RE = re.compile(r"iosv|ios-?xe|csr|cat8|c8000|cat9k|viosl2", re.IGNORECASE)
_MORE_MARKERS = ("--More--", "---(more")

# 状態ファイルに記録するコマンド (機種で使えないコマンドはエラー出力をそのまま記録する)
STATUS_COMMANDS = {
    "ios": [
        "show version",
        "show ip interface brief",
        "show interfaces",
        "show ip route",
        "show cdp neighbors",
        "show vlan brief",
        "show interfaces trunk",
        "show spanning-tree",
        "show logging",
    ],
    "junos": [
        "show version",
        "show interfaces terse",
        "show interfaces",
        "show route",
        "show ospf neighbor",
        "show bgp summary",
        "show ldp session",
        "show l2circuit connections",
        "show lldp neighbors",
        "show log messages | last 200",
    ],
    "sonic": [
        "show interfaces status",
        "show ip interfaces",
        'vtysh -c "show ip route"',
        'vtysh -c "show bgp summary"',
        "show logging | tail -n 200",
    ],
}


def detect_config_kind(node, template_name=""):
    """ノードからどの方式でコンフィグを取得するかを返す ("ios"/"junos"/"sonic"/None)。"""
    node_type = node.get("node_type", "")
    if node_type in ("dynamips", "iou"):
        return "ios"
    if node_type == "qemu":
        if _JUNOS_RE.search(template_name):
            return "junos"
        if _SONIC_RE.search(template_name):
            return "sonic"
        if _QEMU_IOS_RE.search(template_name):
            return "ios"
    return None


def detect_log_kind(node, template_name=""):
    """ノードからどの方式でログを取得するかを返す ("ios"/"junos"/"sonic"/"docker"/None)。"""
    if node.get("node_type") == "docker":
        return "docker"
    return detect_config_kind(node, template_name)


def _last_line(text):
    lines = [l for l in text.replace("\r", "").split("\n") if l.strip()]
    return lines[-1].strip() if lines else ""


def _read_prompt(tn, timeout=3):
    """改行を送って現在のプロンプト行を返す。"""
    tn.write("\r\n")
    _, seen = tn.expect(["#", ">", "$", "%", ":"], timeout)
    # プロンプトの後ろに余計な出力が続かないよう少し待ってから最終行を取る
    _, more = tn.expect(["\x00"], 0.5)
    return _last_line(seen + more)


def _wait_last_line(tn, endings, timeout):
    """受信内容の最終行が endings のいずれかで終わるまで読み、(最終行, 受信内容) を返す。

    "Last login: ..." のように行の途中に "login:" を含む出力で誤判定しないよう、
    部分一致ではなく最終行の末尾で判定する。
    """
    deadline = time.time() + timeout
    seen = ""
    while time.time() < deadline:
        _, chunk = tn.expect(["\x00"], 1)
        seen += chunk
        last = _last_line(seen)
        if last.endswith(endings):
            return last, seen
    return _last_line(seen), seen


EOL_CRLF = "\r\n"
EOL_CR = "\r"


def _run_and_collect(tn, command, prompt, timeout=FETCH_OUTPUT_TIMEOUT, eol=EOL_CRLF):
    """command を実行し、prompt と完全一致する行が出るまでの出力を返す (エコーとプロンプトは除く)。

    eol: 行末。Junos のコンソールは CR と LF をそれぞれ Enter として扱い、CR+LF だと
    空コマンドが1つ余分に実行されてプロンプトが二重に返るため、Junos では CR のみを使う。
    """
    tn.write(command + eol)
    echo = command[:20]
    deadline = time.time() + timeout
    buf = ""
    while time.time() < deadline:
        pattern, seen = tn.expect([prompt, *_MORE_MARKERS], 2)
        buf += seen
        if pattern in _MORE_MARKERS:
            tn.write(" ")
            continue
        # Junos はコマンド受信時にプロンプトを再表示してからエコーを返すことがあるため、
        # エコー行より後ろに現れたプロンプト行だけを出力の終わりとみなす
        idx = buf.find(echo)
        if idx < 0:
            continue
        after_echo = buf[idx:].split("\n", 1)
        if len(after_echo) == 2 and _last_line(after_echo[1]) == prompt:
            break
    else:
        raise ConsoleError(f"'{command}' の出力がタイムアウトしました")

    text = buf.replace("\r", "")
    for marker in _MORE_MARKERS:
        text = re.sub(re.escape(marker) + r"[^\n]*?\x08*\s*", "", text)
    lines = text.split("\n")
    # 先頭のエコー行(コマンド本体を含む行)までを捨て、末尾のプロンプト行を捨てる
    for i, line in enumerate(lines):
        if echo in line:
            lines = lines[i + 1:]
            break
    while lines and (not lines[-1].strip() or lines[-1].strip() == prompt):
        lines.pop()
    return "\n".join(lines).strip("\n") + "\n"


def _section(title, body):
    bar = "=" * 78
    return f"{bar}\n# {title}\n{bar}\n{body.rstrip()}\n\n"


# --- 機種ごとのセッション確立 (戻り値: (プロンプト, 自分でログインしたか)) ---

def _open_ios(tn, enable_password=None):
    deadline = time.time() + FETCH_PROMPT_TIMEOUT
    prompt = ""
    while time.time() < deadline:
        prompt = _read_prompt(tn)
        if prompt.endswith("[yes/no]:"):
            tn.write_line("no")
        elif prompt.endswith(("#", ">")):
            break
    else:
        raise ConsoleError("プロンプトを検出できませんでした (起動中か、コンソールが応答しません)")

    if prompt.endswith(")#"):
        # 他のセッションが設定モードのまま残っている場合は特権モードへ戻す
        tn.write_line("end")
        tn.expect(["#"], 5)
        prompt = _read_prompt(tn)
    if prompt.endswith(">"):
        tn.write_line("enable")
        pattern, _ = tn.expect(["Password:", "#"], 5)
        if pattern == "Password:":
            if not enable_password:
                raise ConsoleError("enable パスワードを要求されましたが、指定されていません")
            tn.write_line(enable_password)
            tn.expect(["#"], 5)
        prompt = _read_prompt(tn)
        if not prompt.endswith("#"):
            raise ConsoleError("enable に失敗しました (パスワード相違の可能性)")
    _run_and_collect(tn, "terminal length 0", prompt, timeout=10)
    return prompt, False


def _open_junos(tn, username=None, password=None):
    username = username or JUNOS_DEFAULT_USERNAME
    logged_in = False
    deadline = time.time() + FETCH_PROMPT_TIMEOUT
    while time.time() < deadline:
        prompt = _read_prompt(tn)
        if prompt.endswith("Password:"):
            # 誰かが途中まで入力した状態。空パスワードを送ってログインからやり直す
            tn.write_line("")
            _wait_last_line(tn, ("login:",), 10)
            continue
        if prompt.endswith("login:"):
            # ユーザー名の後に _read_prompt で改行を送ると空パスワード扱いになるため、
            # Password: を待ってそのまま続けて送る
            tn.write_line(username)
            logged_in = True
            last, _ = _wait_last_line(tn, ("Password:", "%", "#", ">"), 10)
            if last.endswith("Password:"):
                if not password:
                    raise _LoginError("Junos のパスワードを要求されましたが、指定されていません", True)
                tn.write_line(password)
                last, _ = _wait_last_line(tn, ("%", "#", ">", "login:"), 30)
                if last.endswith("login:"):
                    raise _LoginError(f"Junos へのログインに失敗しました (ユーザー {username})", False)
            continue
        if prompt.endswith("%") or (prompt.endswith("#") and ":~" in prompt):
            tn.write_line("cli")
            _wait_last_line(tn, (">",), 20)
            continue
        if prompt.endswith((">", "#")) and "@" in prompt or prompt in ("root>", "root#"):
            try:
                # 長い行が80桁で折り返されないようにする (セッション限り)。失敗しても取得は続ける
                _run_and_collect(tn, "set cli screen-width 1024", prompt, timeout=10, eol=EOL_CR)
            except ConsoleError:
                pass
            return prompt, logged_in
    raise _LoginError("Junos のプロンプトを検出できませんでした (起動中か、認証に失敗)", logged_in)


def _open_sonic(tn, username=None, password=None):
    username = username or SONIC_DEFAULT_USERNAME
    password = password or SONIC_DEFAULT_PASSWORD
    logged_in = False
    deadline = time.time() + FETCH_PROMPT_TIMEOUT
    while time.time() < deadline:
        prompt = _read_prompt(tn)
        if prompt.endswith("login:"):
            tn.write_line(username)
            _wait_last_line(tn, ("Password:",), 10)
            tn.write_line(password)
            last, _ = _wait_last_line(tn, ("$", "login:"), 30)
            if last.endswith("login:"):
                raise _LoginError(f"SONiC へのログインに失敗しました (ユーザー {username})", False)
            logged_in = True
        elif prompt.endswith("$"):
            return prompt, logged_in
        elif prompt.endswith("#"):
            tn.write_line("end")  # vtysh 内に残っていたら抜ける
            tn.write_line("exit")
    raise _LoginError("SONiC のシェルプロンプトを検出できませんでした", logged_in)


class _LoginError(ConsoleError):
    def __init__(self, message, logged_in):
        super().__init__(message)
        self.logged_in = logged_in


def _logout(tn, kind):
    """自分でログインしたセッションを login: まで戻す (Junos: CLI → シェル → ログアウト)。"""
    for _ in range(3):
        last = _read_prompt(tn)
        if last.endswith("login:"):
            return
        if kind == "junos" and last.endswith("#") and "@" in last and ":~" not in last:
            tn.write_line("exit configuration-mode")
        else:
            tn.write_line("exit")
        _wait_last_line(tn, ("login:", "%", "#", ">", "$"), 5)


@contextmanager
def _node_session(base, node, kind, enable_password=None, junos_username=None,
                  junos_password=None, sonic_username=None, sonic_password=None):
    """コンソールに接続し、(プロンプト, コマンド実行関数) を渡す。

    自分でログインした場合は、成功・失敗にかかわらず最後にログアウトする。
    """
    host = get_console_host(base, node)
    port = node.get("console")
    if not host or not port:
        raise ConsoleError("console のホスト/ポートが取得できません")
    if kind not in STATUS_COMMANDS:
        raise ConsoleError(f"node_type={node.get('node_type')!r} の取得には未対応です")

    tn = MiniTelnet(host, port)
    logged_in = False
    try:
        try:
            if kind == "ios":
                prompt, logged_in = _open_ios(tn, enable_password)
            elif kind == "junos":
                prompt, logged_in = _open_junos(tn, junos_username, junos_password)
            else:
                prompt, logged_in = _open_sonic(tn, sonic_username, sonic_password)
        except _LoginError as e:
            logged_in = e.logged_in
            raise

        # Junos が設定モードで残っている場合は、未コミットの変更を壊さないよう run で運用コマンドを実行する
        prefix = "run " if kind == "junos" and prompt.endswith("#") else ""
        suffix = " | no-more" if kind == "junos" else ""
        eol = EOL_CR if kind == "junos" else EOL_CRLF

        def run(cmd, timeout=FETCH_OUTPUT_TIMEOUT):
            return _run_and_collect(tn, prefix + cmd + suffix, prompt, timeout=timeout, eol=eol)

        yield prompt, run
    finally:
        if logged_in:
            try:
                _logout(tn, kind)
            except OSError:
                pass
        tn.close()


def fetch_node_config(base, node, kind, junos_format="text", with_status=True, **auth):
    """起動中ノードのコンソールから現在のコンフィグと状態を取得する。

    auth は _node_session の認証引数。戻り値は (コンフィグのテキスト, 状態のテキスト or None)。
    """
    with _node_session(base, node, kind, **auth) as (prompt, run):
        if kind == "ios":
            config = run("show running-config")
            config = re.sub(r"\ABuilding configuration\.\.\.\n+", "", config)
            if "hostname" not in config and "version" not in config:
                raise ConsoleError("show running-config の出力を取得できませんでした")
        elif kind == "junos":
            config = run("show configuration" + (" | display set" if junos_format == "set" else ""))
            if "version" not in config:
                raise ConsoleError("show configuration の出力を取得できませんでした")
        else:
            config = (
                _section('vtysh -c "show running-config"  (FRR)',
                         run('vtysh -c "show running-config"'))
                + _section("show runningconfiguration all  (config_db)",
                           run("show runningconfiguration all"))
            )

        status = None
        if with_status:
            parts = []
            for cmd in STATUS_COMMANDS[kind]:
                try:
                    out = run(cmd)
                except ConsoleError as e:
                    out = f"(取得失敗: {e})\n"
                parts.append(_section(f"{prompt} {cmd}", out))
            status = "".join(parts)
        return config, status


# ---------------------------------------------------------------------------
# 起動中ノードからのログ取得 (gns3lab logs)
# ---------------------------------------------------------------------------

DEFAULT_LOG_LINES = 1000

_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

# Dockerコンテナ内でログとみなすファイル。-f により /dev/stdout へのリンクなどは除外される。
# パッケージ導入時のログ (イメージ作成時のもの) は装置の動作と無関係なので除く。
# ffmpeg 等の進捗表示は CR だけで行を上書きするため、改行に直してから末尾を取る。
_DOCKER_LOG_SCRIPT = (
    "for f in /var/log/messages /var/log/syslog /var/log/*.log /var/log/*/*.log /tmp/*.log; do "
    "case $f in */alternatives.log|*/dpkg.log|*/bootstrap.log|*/fontconfig.log|*/apt/*) continue;; esac; "
    '[ -f "$f" ] && [ -s "$f" ] && {{ echo "@@FILE $f"; '
    "tr '\\r' '\\n' < \"$f\" | tail -n {lines}; echo; }}; done"
)


def fetch_node_log(base, node, kind, lines=DEFAULT_LOG_LINES, **auth):
    """起動中ノードのログを取得する。ログが無い場合は LogUnavailable を送出する。

    lines は Junos / SONiC / Docker で取得する末尾の行数 (IOS はログバッファ全体を取得する)。
    """
    if kind == "docker":
        return _fetch_docker_log(base, node, lines)

    # Junos のシリアルコンソールは約25行/秒と遅いため、行数に応じて待ち時間を延ばす
    timeout = max(FETCH_OUTPUT_TIMEOUT, lines // 10)
    commands = {
        "ios": ["show clock", "show logging"],
        "junos": ["show system uptime", f"show log messages | last {lines}"],
        "sonic": ["date", f"show logging | tail -n {lines}"],
    }
    with _node_session(base, node, kind, **auth) as (prompt, run):
        clock_cmd, log_cmd = commands[kind]
        clock = run(clock_cmd)
        log = run(log_cmd, timeout)
    if kind == "ios" and re.search(r"Buffer logging:\s+disabled", log):
        raise LogUnavailable(
            "装置のログバッファが無効です。設定モードで logging buffered 64000 を入れると以後のログを取得できます"
        )
    return _section(f"{prompt} {clock_cmd}", clock) + _section(f"{prompt} {log_cmd}", log)


def _fetch_docker_log(base, node, lines):
    """コンテナ内のログファイルを集める。

    メインのコンソールではアプリが動いていることがあるため、別シェルの補助コンソール (aux) を優先する。
    """
    host = get_console_host(base, node)
    port = (node.get("properties") or {}).get("aux")
    if not port and node.get("console_type") == "telnet":
        port = node.get("console")
    if not host or not port:
        raise ConsoleError("補助コンソールのホスト/ポートが取得できません")

    # 目印を引用符で分割して送り、入力のエコーと実際の出力を区別する
    script = _DOCKER_LOG_SCRIPT.format(lines=lines)
    tn = MiniTelnet(host, port)
    try:
        tn.write("\n")
        tn.expect(["#", "$"], 5)
        tn.write(f'echo "@@LOG_""BEGIN"; {script}; echo "@@LOG_""END"\n')
        found, seen = tn.expect(["@@LOG_END"], FETCH_OUTPUT_TIMEOUT)
    finally:
        tn.close()
    if found is None or "@@LOG_BEGIN" not in seen:
        raise ConsoleError("コンテナのシェルから応答がありません")

    text = _ANSI_RE.sub("", seen).replace("\r", "")
    text = text.split("@@LOG_BEGIN", 1)[1].split("@@LOG_END", 1)[0]
    parts = re.split(r"^@@FILE (.+)$", text, flags=re.MULTILINE)
    if len(parts) == 1:
        raise LogUnavailable("/var/log と /tmp にログファイルがありません")
    return "".join(_section(path, body.strip("\n")) for path, body in zip(parts[1::2], parts[2::2]))

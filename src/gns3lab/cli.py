import argparse
import os
import re
import sys
import unicodedata
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from xml.sax.saxutils import escape

import requests
import yaml

from .config import TEMPLATE_MAP_FILENAME, load_config, load_template_map
from .console import (
    DEFAULT_LOG_LINES,
    ConsoleError,
    LogUnavailable,
    detect_config_kind,
    detect_log_kind,
    fetch_node_config,
    fetch_node_log,
    push_node_config,
)

if sys.stdout is not None:
    sys.stdout.reconfigure(encoding="utf-8")
if sys.stderr is not None:
    sys.stderr.reconfigure(encoding="utf-8")

ENDPOINT_RE = re.compile(r"^([^:]+):(\d+)/(\d+)$")


def check_response(res, action):
    print(f"--- {action} ---")
    print("Status:", res.status_code)
    if res.status_code not in (200, 201, 204):
        print("Body:", res.text)
        raise SystemExit(f"{action} 失敗")
    return res.json() if res.text else {}


def load_topology(path):
    with open(path, encoding="utf-8") as f:
        topo = yaml.safe_load(f)

    if "name" not in topo:
        raise SystemExit("topology.yml に name がありません")
    if "nodes" not in topo:
        raise SystemExit("topology.yml に nodes がありません")

    topo.setdefault("links", [])
    topo.setdefault("notes", [])
    return topo


def resolve_project_target(name_or_path):
    """destroyの引数を解決する。topology.yml へのパスならその name: を、
    そうでなければ受け取った文字列(プロジェクト名 or project_id)をそのまま返す。
    """
    path = Path(name_or_path)
    if path.suffix.lower() in (".yml", ".yaml") and path.is_file():
        with open(path, encoding="utf-8") as f:
            topo = yaml.safe_load(f) or {}
        name = topo.get("name")
        if not name:
            raise SystemExit(f"{name_or_path} に name がありません")
        return name
    return name_or_path


def parse_endpoint(endpoint):
    m = ENDPOINT_RE.match(endpoint)
    if not m:
        raise SystemExit(f"リンク定義の形式が不正です: {endpoint} (例: R1:0/0)")
    name, adapter, port = m.groups()
    return name, int(adapter), int(port)


def list_templates(base, auth):
    res = requests.get(f"{base}/templates", auth=auth)
    return check_response(res, "list templates")


def find_project_by_name(base, auth, name):
    res = requests.get(f"{base}/projects", auth=auth)
    projects = check_response(res, "list projects")
    for p in projects:
        if p["name"] == name:
            return p
    return None


def push_configs(base, nodes_by_name, topo):
    """topoの各ノードのconfigを、既にコンソールへ到達可能なノードへ投入する。"""
    configs = {
        name: node_def["config"]
        for name, node_def in topo["nodes"].items()
        if node_def.get("config")
    }
    if not configs:
        return

    print("\n--- 設定投入 ---")
    for node_name, config_text in configs.items():
        node = nodes_by_name.get(node_name)
        node_def = topo["nodes"][node_name]
        if node is None:
            print(f"{node_name}: スキップ (プロジェクト内にノードが見つかりません)")
            continue
        if node.get("status") == "stopped":
            print(f"{node_name}: スキップ (起動していません)")
            continue
        print(f"--- config {node_name} ---")
        try:
            push_node_config(base, node, node_def, config_text)
            print(f"{node_name}: OK")
        except ConsoleError as e:
            print(f"{node_name}: 失敗 - {e}")


def resolve_template_name(role_name, template_map, template_ids):
    """topology.yml の template: (役割名) を対応表で実テンプレート名に解決する。"""
    resolved_name = template_map.get(role_name)
    if resolved_name is None:
        raise SystemExit(
            f"役割名 '{role_name}' が {TEMPLATE_MAP_FILENAME} に定義されていません。\n"
            f"GUIの「テンプレート対応」タブか、{TEMPLATE_MAP_FILENAME} に追加してください。"
        )
    if resolved_name not in template_ids:
        raise SystemExit(
            f"テンプレート '{resolved_name}' ('{role_name}' の対応先) が見つかりません。\n"
            f"`gns3lab templates` で有効なテンプレート名を確認してください。"
        )
    return resolved_name


def _text_width(line, font_size):
    """CJK文字は全角(font_size相当)、それ以外は半角(0.6倍)としておおよその幅を見積もる。"""
    width = 0.0
    for ch in line:
        if unicodedata.east_asian_width(ch) in ("W", "F"):
            width += font_size
        else:
            width += font_size * 0.6
    return width


def build_text_drawing_svg(
    text, font_size=10, font_family="Meiryo, MS Gothic, sans-serif", color="#000000"
):
    """複数行テキストを、GNS3のdrawing(SVG)としてキャンバスに配置できる形式に変換する。

    GNS3デフォルトの "TypeWriter" フォントは日本語グリフを持たないため、
    Windows標準の日本語対応フォントを明示的に指定する。
    また、GNS3デスクトップクライアントは複数行テキストを <tspan> ではなく、
    1つの <text> 要素内にリテラルな改行文字(\\n)を埋め込む形式で扱う
    (<tspan dy=...> 方式だと、クライアント側で再保存された際に行区切りが
    失われて文字が連結されてしまうことを実機で確認した)。
    """
    lines = text.splitlines() or [""]
    line_height = font_size * 1.4
    width = max((_text_width(line, font_size) for line in lines), default=0) + 16
    height = len(lines) * line_height + 10

    content = escape("\n".join(lines))
    return (
        f'<svg width="{width:.0f}" height="{height:.0f}">'
        f'<text fill="{color}" fill-opacity="1.0" font-family="{font_family}" '
        f'font-size="{font_size}">{content}</text></svg>'
    )


def create_drawings(base, auth, project_id, topo):
    notes = topo.get("notes") or []
    if not notes:
        return

    print("\n--- 注釈(notes)配置 ---")
    for i, note in enumerate(notes):
        text = note.get("text", "")
        if not text:
            continue
        payload = {
            "x": note.get("x", 0),
            "y": note.get("y", 0),
            "z": note.get("z", 1),
            "rotation": 0,
            "svg": build_text_drawing_svg(text),
        }
        res = requests.post(f"{base}/projects/{project_id}/drawings", json=payload, auth=auth)
        check_response(res, f"create drawing #{i}")


def cmd_deploy(args):
    base, auth = load_config(args.config)
    topo = load_topology(args.topology)
    template_map = load_template_map(args.template_map)

    existing = find_project_by_name(base, auth, topo["name"])
    if existing:
        raise SystemExit(
            f"プロジェクト '{topo['name']}' は既に存在します (project_id={existing['project_id']})。"
            f" 先に `gns3lab destroy {topo['name']}` してください。"
        )

    res = requests.post(f"{base}/projects", json={"name": topo["name"]}, auth=auth)
    project = check_response(res, "create project")
    project_id = project["project_id"]
    print(f"Project ID: {project_id}")

    template_ids = {t["name"]: t["template_id"] for t in list_templates(base, auth)}

    nodes = {}
    for node_name, node_def in topo["nodes"].items():
        role_name = node_def["template"]
        resolved_name = resolve_template_name(role_name, template_map, template_ids)
        print(f"{node_name}: template '{role_name}' -> '{resolved_name}'")

        payload = {
            "name": node_name,
            "x": node_def.get("x", 0),
            "y": node_def.get("y", 0),
            "compute_id": node_def.get("compute_id", "vm"),
        }
        res = requests.post(
            f"{base}/projects/{project_id}/templates/{template_ids[resolved_name]}",
            json=payload,
            auth=auth,
        )
        nodes[node_name] = check_response(res, f"create node {node_name}")

    for link in topo["links"]:
        if len(link) != 2:
            raise SystemExit(f"リンク定義は2端点で指定してください: {link}")

        n1_name, a1, p1 = parse_endpoint(link[0])
        n2_name, a2, p2 = parse_endpoint(link[1])

        for n in (n1_name, n2_name):
            if n not in nodes:
                raise SystemExit(f"リンクが参照するノードが未定義です: {n}")

        payload = {
            "nodes": [
                {"node_id": nodes[n1_name]["node_id"], "adapter_number": a1, "port_number": p1},
                {"node_id": nodes[n2_name]["node_id"], "adapter_number": a2, "port_number": p2},
            ]
        }
        res = requests.post(f"{base}/projects/{project_id}/links", json=payload, auth=auth)
        check_response(res, f"create link {link[0]} - {link[1]}")

    create_drawings(base, auth, project_id, topo)

    if not args.no_start:
        for node_name, node in nodes.items():
            res = requests.post(
                f"{base}/projects/{project_id}/nodes/{node['node_id']}/start", auth=auth
            )
            check_response(res, f"start {node_name}")
            node["status"] = "started"

    has_configs = any(node_def.get("config") for node_def in topo["nodes"].values())
    if has_configs:
        if args.no_start:
            print("\n--no-start が指定されたため設定投入をスキップしました")
        elif args.no_config:
            print("\n--no-config が指定されたため設定投入をスキップしました")
        else:
            push_configs(base, nodes, topo)

    print(f"\nDeployed '{topo['name']}' (project_id={project_id}) OK")


def cmd_configure(args):
    base, auth = load_config(args.config)
    topo = load_topology(args.topology)

    project = find_project_by_name(base, auth, topo["name"])
    if project is None:
        raise SystemExit(
            f"プロジェクト '{topo['name']}' が見つかりません。先に `gns3lab deploy` してください。"
        )
    project_id = project["project_id"]
    print(f"Project ID: {project_id}")

    res = requests.get(f"{base}/projects/{project_id}/nodes", auth=auth)
    existing_nodes = check_response(res, "list nodes")
    nodes_by_name = {n["name"]: n for n in existing_nodes}

    push_configs(base, nodes_by_name, topo)


def cmd_destroy(args):
    base, auth = load_config(args.config)
    target = resolve_project_target(args.name)

    project = find_project_by_name(base, auth, target)
    if project is None:
        res = requests.get(f"{base}/projects/{target}", auth=auth)
        if res.status_code == 200:
            project = res.json()
        else:
            raise SystemExit(f"プロジェクト '{target}' が見つかりません")

    project_id = project["project_id"]

    res = requests.get(f"{base}/projects/{project_id}/nodes", auth=auth)
    nodes = check_response(res, "list nodes")

    for node in nodes:
        res = requests.post(f"{base}/projects/{project_id}/nodes/{node['node_id']}/stop", auth=auth)
        print(f"--- stop {node['name']} ---")
        print("Status:", res.status_code)

    res = requests.delete(f"{base}/projects/{project_id}", auth=auth)
    check_response(res, "delete project")
    print(f"\nDestroyed '{project['name']}' (project_id={project_id}) OK")


def cmd_list(args):
    base, auth = load_config(args.config)
    projects = check_response(requests.get(f"{base}/projects", auth=auth), "list projects")

    print(f"\n{'name':<30} {'status':<10} project_id")
    print("-" * 80)
    for p in sorted(projects, key=lambda p: p["name"]):
        print(f"{p['name']:<30} {p['status']:<10} {p['project_id']}")


def cmd_status(args):
    base, auth = load_config(args.config)

    project = find_project_by_name(base, auth, args.name)
    if project is None:
        res = requests.get(f"{base}/projects/{args.name}", auth=auth)
        if res.status_code == 200:
            project = res.json()
        else:
            raise SystemExit(f"プロジェクト '{args.name}' が見つかりません")

    project_id = project["project_id"]
    nodes = check_response(requests.get(f"{base}/projects/{project_id}/nodes", auth=auth), "list nodes")
    links = check_response(requests.get(f"{base}/projects/{project_id}/links", auth=auth), "list links")
    templates_by_id = {t["template_id"]: t.get("name", "") for t in list_templates(base, auth)}
    nodes_by_id = {n["node_id"]: n for n in nodes}

    print(f"\nProject: {project['name']}  status={project['status']}  project_id={project_id}\n")

    print(f"{'name':<20} {'template':<28} {'status':<10} console")
    print("-" * 90)
    for n in sorted(nodes, key=lambda n: n["name"]):
        template_name = templates_by_id.get(n.get("template_id"), n.get("node_type", ""))
        console = f"{n['console_host']}:{n['console']}" if n.get("console") else "-"
        print(f"{n['name']:<20} {template_name:<28} {n['status']:<10} {console}")

    print(f"\nlinks ({len(links)}):")
    for link in links:
        endpoints = []
        for ep in link.get("nodes", []):
            node = nodes_by_id.get(ep["node_id"])
            name = node["name"] if node else ep["node_id"]
            endpoints.append(f"{name}:{ep['adapter_number']}/{ep['port_number']}")
        print("  " + " -- ".join(endpoints))


def find_project(base, auth, name_or_id):
    """プロジェクト名 / project_id / topology.yml のパスからプロジェクトを取得する。"""
    target = resolve_project_target(name_or_id)
    project = find_project_by_name(base, auth, target)
    if project is None:
        res = requests.get(f"{base}/projects/{target}", auth=auth)
        if res.status_code == 200:
            project = res.json()
        else:
            raise SystemExit(f"プロジェクト '{target}' が見つかりません")
    return project


def list_backup_targets(base, auth, project_id, detect=detect_config_kind):
    """プロジェクト内の各ノードと、テンプレート名・取得方式(kind)を返す。"""
    nodes = check_response(requests.get(f"{base}/projects/{project_id}/nodes", auth=auth), "list nodes")
    templates_by_id = {t["template_id"]: t.get("name", "") for t in list_templates(base, auth)}
    targets = []
    for n in sorted(nodes, key=lambda n: n["name"]):
        template_name = templates_by_id.get(n.get("template_id"), "")
        targets.append((n, template_name, detect(n, template_name)))
    return targets


def _safe_filename(name):
    return re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_") or "node"


def _console_auth(args):
    """コンソールのログイン情報を、引数 → 環境変数の順に取得する。"""
    return {
        "enable_password": args.enable_password or os.environ.get("GNS3LAB_ENABLE_PASSWORD"),
        "junos_username": args.junos_user,
        "junos_password": args.junos_password or os.environ.get("GNS3LAB_JUNOS_PASSWORD"),
    }


def _node_header(project, node, template_name, kind, started):
    return (
        f"装置名      : {node['name']}\n"
        f"プロジェクト: {project['name']}\n"
        f"取得日時    : {started:%Y-%m-%d %H:%M:%S}\n"
        f"種別        : {kind} (node_type={node.get('node_type')}, template={template_name or '-'})\n"
        f"コンソール  : {node.get('console_host')}:{node.get('console')}\n\n"
    )


def _write_text(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


def _collect_from_nodes(args, title, detect, fetch_and_save, dir_suffix=""):
    """対象ノードから並行して取得・保存する (backup / logs 共通)。

    fetch_and_save(base, project, node, template_name, kind, outdir, stem, started) は1ノード分を
    取得・保存し、表示メッセージのリストを返す。1台でも保存できたら保存先ディレクトリを返す。
    """
    base, auth = load_config(args.config)
    project = find_project(base, auth, args.name)
    project_id = project["project_id"]
    print(f"Project: {project['name']}  project_id={project_id}")

    wanted = {n.strip() for n in (args.nodes or "").split(",") if n.strip()}
    targets = list_backup_targets(base, auth, project_id, detect)
    unknown = wanted - {n["name"] for n, _, _ in targets}
    if unknown:
        raise SystemExit(f"プロジェクト内に見つからないノード: {', '.join(sorted(unknown))}")

    outdir = Path(args.output or "backups") / (
        f"{_safe_filename(project['name'])}_{datetime.now():%Y%m%d_%H%M%S}{dir_suffix}"
    )

    saved, skipped, failed = [], [], []
    print(f"\n--- {title} ---")
    jobs = []
    for node, template_name, kind in targets:
        name = node["name"]
        if wanted and name not in wanted:
            continue
        if node.get("status") != "started":
            print(f"{name}: スキップ (起動していません: status={node.get('status')})")
            skipped.append(name)
            continue
        if kind is None:
            print(f"{name}: スキップ (取得方式が未対応: node_type={node.get('node_type')}, "
                  f"template={template_name or '-'})")
            skipped.append(name)
            continue
        jobs.append((node, template_name, kind))

    def run_one(node, template_name, kind):
        """1ノード分を取得して保存し、(結果の追加先リスト, 表示メッセージ) を返す。"""
        started = datetime.now()
        # ファイル名: 装置名_日付_時刻*.txt (時刻は取得開始時刻)
        stem = f"{_safe_filename(node['name'])}_{started:%Y%m%d_%H%M%S}"
        try:
            messages = fetch_and_save(
                base, project, node, template_name, kind, outdir, stem, started
            )
        except LogUnavailable as e:
            return skipped, [f"{node['name']}: スキップ ({e})"]
        except (ConsoleError, OSError) as e:
            return failed, [f"{node['name']}: 失敗 - {e}"]
        messages[-1] += f"  [{(datetime.now() - started).total_seconds():.0f}秒]"
        return saved, messages

    # コンソールの表示速度が遅い機種 (Junos で数十秒/台) があるため、ノードを並行して取得する
    for node, _, kind in jobs:
        print(f"{node['name']}: 取得開始 ({kind}, {node.get('console_host')}:{node.get('console')})",
              flush=True)
    parallel = max(1, getattr(args, "parallel", None) or 6)
    with ThreadPoolExecutor(max_workers=parallel) as pool:
        futures = {pool.submit(run_one, *job): job[0]["name"] for job in jobs}
        for future in as_completed(futures):
            name = futures[future]
            try:
                result, messages = future.result()
            except Exception as e:  # 想定外の例外でも他ノードの取得は続ける
                result, messages = failed, [f"{name}: 失敗 - {e}"]
            print("\n".join(messages), flush=True)
            result.append(name)

    print(f"\n保存 {len(saved)} / スキップ {len(skipped)} / 失敗 {len(failed)}")
    if saved:
        print(f"保存先: {outdir.resolve()}")
    if failed:
        print(f"失敗したノード: {', '.join(failed)}")
    return outdir if saved else None


def cmd_backup(args):
    """起動中プロジェクトの各ノードからコンソール経由で現在のコンフィグと状態を取得し、ローカルへ保存する。"""
    with_status = not getattr(args, "no_status", False)

    def fetch_and_save(base, project, node, template_name, kind, outdir, stem, started):
        config, status = fetch_node_config(
            base, node, kind,
            junos_format=args.junos_format,
            with_status=with_status,
            **_console_auth(args),
        )
        name = node["name"]
        config_path = outdir / f"{stem}.txt"
        _write_text(config_path, config)
        messages = [f"{name}: コンフィグ -> {config_path.name} ({len(config.splitlines())} 行)"]
        if status is not None:
            status_path = outdir / f"{stem}_status.txt"
            _write_text(status_path, _node_header(project, node, template_name, kind, started) + status)
            messages.append(f"{name}: 状態     -> {status_path.name} ({len(status.splitlines())} 行)")
        return messages

    title = "コンフィグ" + ("・状態" if with_status else "") + "取得"
    return _collect_from_nodes(args, title, detect_config_kind, fetch_and_save)


def cmd_logs(args):
    """起動中プロジェクトの各ノードからログを取得し、装置ごとのテキストファイルとしてローカルへ保存する。"""
    lines = args.lines or DEFAULT_LOG_LINES

    def fetch_and_save(base, project, node, template_name, kind, outdir, stem, started):
        log = fetch_node_log(base, node, kind, lines=lines, **_console_auth(args))
        path = outdir / f"{stem}_log.txt"
        _write_text(path, _node_header(project, node, template_name, kind, started) + log)
        return [f"{node['name']}: ログ -> {path.name} ({len(log.splitlines())} 行)"]

    return _collect_from_nodes(args, "ログ取得", detect_log_kind, fetch_and_save, "_logs")


def describe_template_ports(t):
    """テンプレートのアダプタ/ポート構成を、linksに書く adapter/port の目安として表示する。"""
    node_type = t.get("node_type")

    if node_type in ("ethernet_switch", "ethernet_hub"):
        ports = t.get("ports_mapping") or []
        if not ports:
            return "-"
        return f"{len(ports)}ports (0/0-{len(ports) - 1}/0)"

    if node_type == "vpcs":
        return "1adapter (0/0固定)"

    if node_type == "dynamips":
        slots = [f"slot{i}={t[f'slot{i}']}" for i in range(7) if t.get(f"slot{i}")]
        return ", ".join(slots) if slots else "-"

    adapters = t.get("adapters")
    if adapters is not None:
        return f"{adapters}adapters (0/0-{adapters - 1}/0)"

    return "-"


def cmd_templates(args):
    base, auth = load_config(args.config)
    templates = list_templates(base, auth)

    print(f"\n{'name':<30} {'category':<12} {'ports':<28} template_id")
    print("-" * 100)
    for t in sorted(templates, key=lambda t: t.get("name", "")):
        print(
            f"{t.get('name', ''):<30} {t.get('category', ''):<12} "
            f"{describe_template_ports(t):<28} {t.get('template_id', '')}"
        )


def _positive_int(value):
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("1以上の整数を指定してください")
    return number


def _add_collect_arguments(parser):
    """backup / logs 共通の引数 (対象ノード・ログイン情報・並列数)。"""
    parser.add_argument("name", help="プロジェクト名 / project_id / topology.yml のパス(name: を使用)")
    parser.add_argument("--nodes", help="対象ノードをカンマ区切りで指定 (省略時は全ノード)")
    parser.add_argument("--enable-password", help="IOS の enable パスワード (環境変数 GNS3LAB_ENABLE_PASSWORD でも可)")
    parser.add_argument("--junos-user", default="root", help="Junos のログインユーザー (既定: root)")
    parser.add_argument(
        "--junos-password", help="Junos のログインパスワード (環境変数 GNS3LAB_JUNOS_PASSWORD でも可)"
    )
    parser.add_argument(
        "--parallel", type=int, default=6, help="同時に取得するノード数 (既定: 6)"
    )


def main():
    parser = argparse.ArgumentParser(prog="gns3lab", description="GNS3トポロジ管理CLI (containerlab風)")
    parser.add_argument(
        "-c", "--config", help="設定ファイルのパス (省略時はカレントディレクトリの gns3lab_config.yml)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_deploy = sub.add_parser("deploy", help="トポロジをデプロイする")
    p_deploy.add_argument("topology", help="topology.yml へのパス")
    p_deploy.add_argument("--no-start", action="store_true", help="ノードを起動しない")
    p_deploy.add_argument(
        "--no-config", action="store_true", help="定義されたconfigの自動投入を行わない"
    )
    p_deploy.add_argument(
        "-m",
        "--template-map",
        help="テンプレート対応表のパス (省略時はカレントディレクトリの gns3lab_templates.yml)",
    )
    p_deploy.set_defaults(func=cmd_deploy)

    p_configure = sub.add_parser(
        "configure", help="既存プロジェクトの起動中ノードへconfigを再投入する"
    )
    p_configure.add_argument("topology", help="topology.yml へのパス")
    p_configure.set_defaults(func=cmd_configure)

    p_destroy = sub.add_parser("destroy", help="プロジェクトを停止・削除する")
    p_destroy.add_argument(
        "name", help="プロジェクト名 / project_id / topology.yml のパス(name: を使用)"
    )
    p_destroy.set_defaults(func=cmd_destroy)

    p_list = sub.add_parser("list", help="既存プロジェクト一覧を表示する")
    p_list.set_defaults(func=cmd_list)

    p_status = sub.add_parser(
        "status", help="指定プロジェクトのノード/リンクの現在状態を一覧表示する"
    )
    p_status.add_argument("name", help="プロジェクト名 または project_id")
    p_status.set_defaults(func=cmd_status)

    p_backup = sub.add_parser(
        "backup", help="起動中プロジェクトの各ノードの現在のコンフィグをローカルへ保存する"
    )
    _add_collect_arguments(p_backup)
    p_backup.add_argument(
        "-o", "--output", help="保存先ディレクトリ (省略時は ./backups)。この下に <プロジェクト名>_<日付>_<時刻>/ を作り、"
        "装置名_日付_時刻.txt (コンフィグ) と 装置名_日付_時刻_status.txt (状態) を保存する"
    )
    p_backup.add_argument(
        "--junos-format", choices=["text", "set"], default="text",
        help="Junos のコンフィグ形式: text=階層形式 / set=set形式",
    )
    p_backup.add_argument(
        "--no-status", action="store_true",
        help="状態ファイル(インタフェース・ルーティングテーブル・ログ等)を保存しない",
    )
    p_backup.set_defaults(func=cmd_backup)

    p_logs = sub.add_parser(
        "logs", help="起動中プロジェクトの各ノードのログを装置ごとのテキストファイルへ保存する"
    )
    _add_collect_arguments(p_logs)
    p_logs.add_argument(
        "-o", "--output", help="保存先ディレクトリ (省略時は ./backups)。この下に "
        "<プロジェクト名>_<日付>_<時刻>_logs/ を作り、装置名_日付_時刻_log.txt を保存する"
    )
    p_logs.add_argument(
        "--lines", type=_positive_int, default=DEFAULT_LOG_LINES,
        help="Junos / SONiC / Docker で取得する末尾の行数 (既定: %(default)s。IOS はログバッファ全体)",
    )
    p_logs.set_defaults(func=cmd_logs)

    p_templates = sub.add_parser("templates", help="利用可能なテンプレート一覧を表示する")
    p_templates.set_defaults(func=cmd_templates)

    args = parser.parse_args()
    args.func(args)


if __name__ == "__main__":
    main()

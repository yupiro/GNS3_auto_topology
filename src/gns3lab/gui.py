import os
import queue
import re
import threading
import tkinter as tk
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tkinter import filedialog, messagebox, scrolledtext, ttk
from types import SimpleNamespace

import requests
import yaml

from .cli import (
    cmd_backup,
    cmd_configure,
    cmd_deploy,
    cmd_destroy,
    cmd_logs,
    cmd_status,
    cmd_templates,
    parse_endpoint,
)
from .config import load_config
from .console import detect_config_kind, detect_log_kind

TOPO_COLORS = {
    "router": {"fill": "#e3eafd", "outline": "#3763e8"},
    "switch": {"fill": "#dcf5ec", "outline": "#0f9d78"},
    "endpoint": {"fill": "#faecd4", "outline": "#c9820a"},
}


ROUTER_PLATFORM_RE = re.compile(r"^C\d{3,4}")


def _classify_template(template):
    t = (template or "").upper()
    if (
        "L3" in t
        or "ROUTER" in t
        or "CSR" in t
        or "ASR" in t
        or "ISR" in t
        or "XR" in t
        or ROUTER_PLATFORM_RE.match(t)
    ):
        return "router"
    if "L2" in t or "SW" in t or "SWITCH" in t:
        return "switch"
    return "endpoint"


class QueueWriter:
    def __init__(self, q):
        self.q = q

    def write(self, s):
        if s:
            self.q.put(s)

    def flush(self):
        pass


class App:
    def __init__(self, root):
        self.root = root
        self.queue = queue.Queue()
        self._redraw_job = None

        root.title("gns3lab")
        root.geometry("1040x820")
        root.minsize(900, 650)

        config_frame = ttk.Frame(root, padding=8)
        config_frame.pack(fill="x")
        ttk.Label(config_frame, text="設定ファイル:").pack(side="left")
        self.config_var = tk.StringVar(value=str(Path.cwd() / "gns3lab_config.yml"))
        ttk.Entry(config_frame, textvariable=self.config_var).pack(
            side="left", padx=4, fill="x", expand=True
        )
        ttk.Button(config_frame, text="参照...", command=self.browse_config).pack(side="left")

        notebook = ttk.Notebook(root)
        notebook.pack(fill="x", padx=8, pady=4)

        self._build_topology_tab(notebook)
        self._build_project_tab(notebook)
        self._build_backup_tab(notebook)
        self._build_templates_tab(notebook)
        self._build_template_map_tab(notebook)

        self.notebook = notebook
        notebook.bind("<<NotebookTabChanged>>", self._on_tab_changed)

        out_frame = ttk.Frame(root, padding=8)
        out_frame.pack(fill="both", expand=True)
        ttk.Label(out_frame, text="出力:").pack(anchor="w")
        self.output = scrolledtext.ScrolledText(out_frame, font=("Consolas", 9))
        self.output.pack(fill="both", expand=True)

        self.root.after(100, self._poll_queue)

    # --- tabs ---

    def _build_topology_tab(self, notebook):
        frame = ttk.Frame(notebook, padding=10)
        notebook.add(frame, text="トポロジ編集 / Deploy")

        path_row = ttk.Frame(frame)
        path_row.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))
        ttk.Label(path_row, text="ファイル:").pack(side="left")
        self.topology_var = tk.StringVar(value=str(Path.cwd() / "topology.yml"))
        ttk.Entry(path_row, textvariable=self.topology_var).pack(
            side="left", padx=4, fill="x", expand=True
        )
        ttk.Button(path_row, text="開く...", command=self.open_topology_editor).pack(side="left")
        ttk.Button(path_row, text="保存", command=self.save_topology_editor).pack(
            side="left", padx=(4, 0)
        )

        editor_frame = ttk.Frame(frame)
        editor_frame.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        ttk.Label(editor_frame, text="YAML:").pack(anchor="w")
        self.topo_editor = scrolledtext.ScrolledText(
            editor_frame, font=("Consolas", 10), width=46, undo=True
        )
        self.topo_editor.pack(fill="both", expand=True)
        self.topo_editor.bind("<KeyRelease>", self._schedule_topology_redraw)

        canvas_frame = ttk.Frame(frame)
        canvas_frame.grid(row=1, column=1, sticky="nsew")
        ttk.Label(canvas_frame, text="構成図 (自動プレビュー):").pack(anchor="w")
        self.topo_canvas = tk.Canvas(
            canvas_frame,
            background="white",
            highlightthickness=1,
            highlightbackground="#c7cfdb",
            width=480,
            height=320,
        )
        self.topo_canvas.pack(fill="both", expand=True)
        self.topo_canvas.bind("<Configure>", self._schedule_topology_redraw)
        self.topo_status = ttk.Label(canvas_frame, text="")
        self.topo_status.pack(anchor="w", pady=(4, 0))

        deploy_box = ttk.LabelFrame(frame, text="Deploy", padding=8)
        deploy_box.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        deploy_box.columnconfigure(1, weight=1)

        ttk.Label(deploy_box, text="テンプレート対応表:").grid(row=0, column=0, sticky="w")
        self.template_map_var = tk.StringVar(
            value=str(Path.cwd() / "gns3lab_templates.yml")
        )
        ttk.Entry(deploy_box, textvariable=self.template_map_var).grid(
            row=0, column=1, sticky="ew", padx=4
        )
        ttk.Button(deploy_box, text="参照...", command=self.browse_template_map).grid(
            row=0, column=2
        )

        self.no_start_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            deploy_box, text="起動しない (--no-start)", variable=self.no_start_var
        ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(6, 0))

        self.no_config_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            deploy_box, text="設定を投入しない (--no-config)", variable=self.no_config_var
        ).grid(row=2, column=0, columnspan=2, sticky="w")

        ttk.Button(deploy_box, text="Deploy 実行", command=self.run_deploy).grid(
            row=3, column=0, sticky="w", pady=(6, 0)
        )
        ttk.Button(
            deploy_box, text="設定を再投入 (configure)", command=self.run_configure
        ).grid(row=3, column=1, sticky="w", pady=(6, 0))

        frame.columnconfigure(0, weight=1)
        frame.columnconfigure(1, weight=1)
        frame.rowconfigure(1, weight=1)

        self._load_topology_into_editor(initial=True)

    def _build_project_tab(self, notebook):
        frame = ttk.Frame(notebook, padding=10)
        notebook.add(frame, text="プロジェクト管理")

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="一覧を更新", command=self.refresh_list_tree).pack(side="left")
        ttk.Button(
            btn_row, text="選択したプロジェクトの状態を表示", command=self.show_selected_status
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            btn_row, text="選択したプロジェクトを削除", command=self.destroy_selected_from_list
        ).pack(side="left", padx=(6, 0))
        ttk.Button(
            btn_row, text="選択したプロジェクトのコンフィグ・ログを保存...", command=self.open_backup_for_selected
        ).pack(side="left", padx=(6, 0))

        columns = ("name", "status", "project_id")
        self.list_tree = ttk.Treeview(frame, columns=columns, show="headings", height=14)
        for col, width in (("name", 220), ("status", 90), ("project_id", 280)):
            self.list_tree.heading(col, text=col)
            self.list_tree.column(col, width=width, anchor="w")
        self.list_tree.pack(fill="both", expand=True, pady=(6, 0))

    def _build_backup_tab(self, notebook):
        frame = ttk.Frame(notebook, padding=10)
        notebook.add(frame, text="コンフィグ・ログ保存")
        self.backup_frame = frame
        frame.columnconfigure(1, weight=1)

        ttk.Label(frame, text="プロジェクト:").grid(row=0, column=0, sticky="w")
        self.backup_project_var = tk.StringVar()
        self.backup_project_combo = ttk.Combobox(
            frame, textvariable=self.backup_project_var, state="readonly", width=40
        )
        self.backup_project_combo.grid(row=0, column=1, sticky="w", padx=4)
        self.backup_project_combo.bind(
            "<<ComboboxSelected>>", lambda e: self.refresh_backup_nodes()
        )
        proj_btns = ttk.Frame(frame)
        proj_btns.grid(row=0, column=2, sticky="w")
        ttk.Button(proj_btns, text="一覧を更新", command=self.refresh_backup_projects).pack(
            side="left"
        )
        ttk.Button(proj_btns, text="ノードを再表示", command=self.refresh_backup_nodes).pack(
            side="left", padx=(6, 0)
        )

        ttk.Label(
            frame,
            text="対象ノード (複数選択可。選択しない場合は起動中の対応ノードすべて):",
        ).grid(row=1, column=0, columnspan=3, sticky="w", pady=(8, 2))
        columns = ("name", "status", "kind", "template", "console")
        self.backup_tree = ttk.Treeview(
            frame, columns=columns, show="headings", height=7, selectmode="extended"
        )
        for col, title, width in (
            ("name", "ノード", 140),
            ("status", "状態", 80),
            ("kind", "取得方式", 120),
            ("template", "テンプレート", 260),
            ("console", "コンソール", 150),
        ):
            self.backup_tree.heading(col, text=title)
            self.backup_tree.column(col, width=width, anchor="w")
        self.backup_tree.grid(row=2, column=0, columnspan=3, sticky="ew")

        ttk.Label(frame, text="保存先:").grid(row=3, column=0, sticky="w", pady=(8, 0))
        self.backup_dir_var = tk.StringVar(value=str(Path.cwd() / "backups"))
        ttk.Entry(frame, textvariable=self.backup_dir_var).grid(
            row=3, column=1, sticky="ew", padx=4, pady=(8, 0)
        )
        dir_btns = ttk.Frame(frame)
        dir_btns.grid(row=3, column=2, sticky="w", pady=(8, 0))
        ttk.Button(dir_btns, text="参照...", command=self.browse_backup_dir).pack(side="left")
        ttk.Button(dir_btns, text="フォルダを開く", command=self.open_backup_dir).pack(
            side="left", padx=(6, 0)
        )

        opt = ttk.Frame(frame)
        opt.grid(row=4, column=0, columnspan=3, sticky="w", pady=(6, 0))
        self.backup_status_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            opt,
            text="状態ファイルも保存 (インタフェース情報・ルーティングテーブル・show log など)",
            variable=self.backup_status_var,
        ).pack(side="left")
        ttk.Label(opt, text="   Junos 形式:").pack(side="left")
        self.backup_junos_format_var = tk.StringVar(value="階層形式")
        ttk.Combobox(
            opt,
            textvariable=self.backup_junos_format_var,
            values=["階層形式", "set形式"],
            state="readonly",
            width=10,
        ).pack(side="left", padx=4)

        auth = ttk.Frame(frame)
        auth.grid(row=5, column=0, columnspan=3, sticky="w", pady=(6, 0))
        ttk.Label(auth, text="Junos ユーザー:").pack(side="left")
        self.backup_junos_user_var = tk.StringVar(value="root")
        ttk.Entry(auth, textvariable=self.backup_junos_user_var, width=12).pack(
            side="left", padx=(4, 12)
        )
        ttk.Label(auth, text="Junos パスワード:").pack(side="left")
        self.backup_junos_pw_var = tk.StringVar(value=os.environ.get("GNS3LAB_JUNOS_PASSWORD", ""))
        ttk.Entry(auth, textvariable=self.backup_junos_pw_var, show="*", width=16).pack(
            side="left", padx=(4, 12)
        )
        ttk.Label(auth, text="IOS enable パスワード:").pack(side="left")
        self.backup_enable_pw_var = tk.StringVar(
            value=os.environ.get("GNS3LAB_ENABLE_PASSWORD", "")
        )
        ttk.Entry(auth, textvariable=self.backup_enable_pw_var, show="*", width=16).pack(
            side="left", padx=4
        )

        run_row = ttk.Frame(frame)
        run_row.grid(row=6, column=0, columnspan=3, sticky="w", pady=(8, 0))
        self.backup_button = ttk.Button(run_row, text="コンフィグを保存", command=self.run_backup)
        self.backup_button.pack(side="left")
        self.logs_button = ttk.Button(run_row, text="ログを保存", command=self.run_logs)
        self.logs_button.pack(side="left", padx=(6, 0))
        self.backup_result_label = ttk.Label(
            run_row,
            text="ファイル名: 装置名_日付_時刻.txt (コンフィグ) / _status.txt (状態) / _log.txt (ログ)",
            foreground="#667085",
        )
        self.backup_result_label.pack(side="left", padx=(10, 0))
        self._last_backup_dir = None

    def _build_templates_tab(self, notebook):
        frame = ttk.Frame(notebook, padding=10)
        notebook.add(frame, text="templates")
        ttk.Button(frame, text="Templates 実行", command=self.run_templates).pack(anchor="w")

    def _build_template_map_tab(self, notebook):
        frame = ttk.Frame(notebook, padding=10)
        notebook.add(frame, text="テンプレート対応")

        path_row = ttk.Frame(frame)
        path_row.pack(fill="x")
        ttk.Label(path_row, text="ファイル:").pack(side="left")
        self.template_map_edit_path_var = tk.StringVar(
            value=str(Path.cwd() / "gns3lab_templates.yml")
        )
        ttk.Entry(path_row, textvariable=self.template_map_edit_path_var).pack(
            side="left", padx=4, fill="x", expand=True
        )
        ttk.Button(path_row, text="参照...", command=self.browse_template_map_editor).pack(
            side="left"
        )

        btn_row = ttk.Frame(frame)
        btn_row.pack(fill="x", pady=(6, 6))
        ttk.Button(btn_row, text="開く", command=self.load_template_map_editor).pack(side="left")
        ttk.Button(btn_row, text="保存", command=self.save_template_map_editor).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(
            btn_row,
            text="サーバーのテンプレート一覧を取得",
            command=self.refresh_template_choices,
        ).pack(side="left", padx=(6, 0))
        ttk.Button(btn_row, text="行を追加", command=lambda: self.add_template_map_row()).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(
            btn_row,
            text="トポロジ編集タブから未登録の役割名を追加",
            command=self.add_missing_roles_from_topology,
        ).pack(side="left", padx=(6, 0))

        header = ttk.Frame(frame)
        header.pack(fill="x")
        ttk.Label(header, text="役割名 (topology.ymlのtemplate:に書く名前)", width=38).pack(
            side="left"
        )
        ttk.Label(header, text="実テンプレート名 (GNS3サーバーに登録済み)").pack(side="left")

        self.template_rows_frame = ttk.Frame(frame)
        self.template_rows_frame.pack(fill="both", expand=True, pady=(2, 0))

        self.template_map_status = ttk.Label(frame, text="")
        self.template_map_status.pack(anchor="w", pady=(4, 0))

        self.template_rows = []
        self._template_choices = []
        self.load_template_map_editor()

    def _on_tab_changed(self, event):
        notebook = event.widget
        tab = notebook.nametowidget(notebook.select())
        notebook.update_idletasks()
        notebook.configure(height=tab.winfo_reqheight())

    # --- file pickers ---

    def browse_config(self):
        path = filedialog.askopenfilename(
            title="設定ファイルを選択", filetypes=[("YAML", "*.yml *.yaml"), ("All", "*.*")]
        )
        if path:
            self.config_var.set(path)

    def browse_template_map(self):
        path = filedialog.askopenfilename(
            title="テンプレート対応表ファイルを選択",
            filetypes=[("YAML", "*.yml *.yaml"), ("All", "*.*")],
        )
        if path:
            self.template_map_var.set(path)

    # --- テンプレート対応 (役割名 -> 実テンプレート名) ---

    def browse_template_map_editor(self):
        path = filedialog.askopenfilename(
            title="テンプレート対応表ファイルを選択",
            filetypes=[("YAML", "*.yml *.yaml"), ("All", "*.*")],
        )
        if path:
            self.template_map_edit_path_var.set(path)
            self.load_template_map_editor()

    def add_template_map_row(self, role="", template=""):
        row = ttk.Frame(self.template_rows_frame)
        row.pack(fill="x", pady=1)

        role_var = tk.StringVar(value=role)
        ttk.Entry(row, textvariable=role_var, width=38).pack(side="left")

        template_var = tk.StringVar(value=template)
        combo = ttk.Combobox(
            row, textvariable=template_var, values=self._template_choices, width=42
        )
        combo.pack(side="left", padx=(4, 0))

        entry = {"role": role_var, "template": template_var, "frame": row, "combo": combo}

        def remove():
            row.destroy()
            self.template_rows.remove(entry)

        ttk.Button(row, text="削除", command=remove).pack(side="left", padx=(4, 0))

        self.template_rows.append(entry)
        return entry

    def load_template_map_editor(self):
        for entry in list(self.template_rows):
            entry["frame"].destroy()
        self.template_rows.clear()

        path = Path(self.template_map_edit_path_var.get())
        if not path.is_file():
            example_path = path.with_name(path.name + ".example")
            if example_path.is_file():
                path = example_path
                self.template_map_status.config(
                    text=f"{path.name} が無いため example から読み込みました。"
                    "「保存」で実ファイルとして書き出してください。",
                    foreground="#c9820a",
                )
            else:
                self.template_map_status.config(
                    text="ファイルが無いので新規作成します。「行を追加」で役割を登録してください。",
                    foreground="#c9820a",
                )
                return
        else:
            self.template_map_status.config(text=f"読み込みました: {path}", foreground="#0f9d78")

        try:
            with open(path, encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError) as e:
            self.template_map_status.config(text=f"読み込み失敗: {e}", foreground="#b3261e")
            return

        for role, template in (data.get("templates") or {}).items():
            self.add_template_map_row(role, template)

    def save_template_map_editor(self):
        path_str = self.template_map_edit_path_var.get()
        if not path_str:
            return

        templates = {}
        for entry in self.template_rows:
            role = entry["role"].get().strip()
            template = entry["template"].get().strip()
            if not role or not template:
                continue
            templates[role] = template

        try:
            with open(path_str, "w", encoding="utf-8") as f:
                yaml.safe_dump(
                    {"templates": templates}, f, allow_unicode=True, sort_keys=False
                )
        except OSError as e:
            self.template_map_status.config(text=f"保存失敗: {e}", foreground="#b3261e")
            return

        self.template_map_status.config(
            text=f"保存しました: {path_str} ({len(templates)}件)", foreground="#0f9d78"
        )

    def refresh_template_choices(self):
        config_arg = self.config_var.get() or None

        def worker():
            try:
                base, auth = load_config(config_arg)
                res = requests.get(f"{base}/templates", auth=auth)
                res.raise_for_status()
                names = sorted(t.get("name", "") for t in res.json())
            except SystemExit as e:
                self.queue.put(f"\n[エラー] {e}\n")
                return
            except requests.exceptions.ConnectionError as e:
                self.queue.put(
                    "\n[エラー] GNS3サーバーに接続できません。"
                    "サーバーが起動しているか、設定ファイルの接続先(URL/ポート)が"
                    f"正しいか確認してください。\n詳細: {e}\n"
                )
                return
            except Exception as e:
                self.queue.put(f"\n[エラー] テンプレート一覧の取得に失敗しました: {e}\n")
                return
            self.root.after(0, lambda: self._set_template_choices(names))

        threading.Thread(target=worker, daemon=True).start()

    def _set_template_choices(self, names):
        self._template_choices = names
        for entry in self.template_rows:
            entry["combo"]["values"] = names
        self.queue.put(f"\nテンプレート一覧を取得しました ({len(names)}件)\n")

    def add_missing_roles_from_topology(self):
        text = self.topo_editor.get("1.0", "end-1c")
        try:
            topo = yaml.safe_load(text) or {}
        except yaml.YAMLError as e:
            self.template_map_status.config(
                text=f"トポロジ編集タブのYAML解析に失敗: {e}", foreground="#b3261e"
            )
            return

        existing_roles = {entry["role"].get() for entry in self.template_rows}
        added = 0
        for node in (topo.get("nodes") or {}).values():
            role = node.get("template")
            if role and role not in existing_roles:
                self.add_template_map_row(role)
                existing_roles.add(role)
                added += 1

        self.template_map_status.config(
            text=f"未登録の役割名を{added}件追加しました。実テンプレート名を入力して保存してください。"
            if added
            else "トポロジ編集タブの役割名はすべて登録済みです。",
            foreground="#0f9d78",
        )

    # --- topology editor ---

    def open_topology_editor(self):
        path = filedialog.askopenfilename(
            title="トポロジファイルを選択", filetypes=[("YAML", "*.yml *.yaml"), ("All", "*.*")]
        )
        if path:
            self.topology_var.set(path)
            self._load_topology_into_editor()

    def _load_topology_into_editor(self, initial=False):
        path = Path(self.topology_var.get())
        if path.is_file():
            try:
                text = path.read_text(encoding="utf-8")
            except OSError as e:
                self.topo_status.config(text=f"読み込み失敗: {e}", foreground="#b3261e")
                return
            self.topo_editor.delete("1.0", "end")
            self.topo_editor.insert("1.0", text)
        elif not initial:
            self.topo_status.config(text=f"ファイルが見つかりません: {path}", foreground="#b3261e")
            return
        self._redraw_topology()

    def save_topology_editor(self):
        path_str = self.topology_var.get()
        if not path_str:
            return
        path = Path(path_str)
        try:
            path.write_text(self.topo_editor.get("1.0", "end-1c"), encoding="utf-8")
        except OSError as e:
            self.topo_status.config(text=f"保存失敗: {e}", foreground="#b3261e")
            return
        self.topo_status.config(text=f"保存しました: {path}", foreground="#0f9d78")

    def _schedule_topology_redraw(self, event=None):
        if self._redraw_job is not None:
            self.root.after_cancel(self._redraw_job)
        self._redraw_job = self.root.after(400, self._redraw_topology)

    def _redraw_topology(self):
        self._redraw_job = None
        canvas = self.topo_canvas
        canvas.delete("all")
        try:
            self._draw_topology(canvas)
        except Exception as e:
            self.topo_status.config(text=f"エラー: {e}", foreground="#b3261e")

    def _draw_topology(self, canvas):
        text = self.topo_editor.get("1.0", "end-1c")
        topo = yaml.safe_load(text) or {}
        nodes = topo.get("nodes") or {}
        if not nodes:
            raise ValueError("nodes が定義されていません")

        links = topo.get("links") or []

        width = max(canvas.winfo_width(), 200)
        height = max(canvas.winfo_height(), 200)
        pad = 50

        xs = [n.get("x", 0) for n in nodes.values()]
        ys = [n.get("y", 0) for n in nodes.values()]
        xspan = max(max(xs) - min(xs), 1)
        yspan = max(max(ys) - min(ys), 1)
        scale = min((width - 2 * pad) / xspan, (height - 2 * pad) / yspan)
        scale = max(min(scale, 2.0), 0.05)

        raw = {name: (n.get("x", 0) * scale, n.get("y", 0) * scale) for name, n in nodes.items()}
        rxs = [p[0] for p in raw.values()]
        rys = [p[1] for p in raw.values()]
        off_x = width / 2 - (min(rxs) + max(rxs)) / 2
        off_y = height / 2 - (min(rys) + max(rys)) / 2
        pos = {name: (x + off_x, y + off_y) for name, (x, y) in raw.items()}

        for link in links:
            if not isinstance(link, (list, tuple)) or len(link) != 2:
                continue
            try:
                n1, a1, p1 = parse_endpoint(link[0])
                n2, a2, p2 = parse_endpoint(link[1])
            except SystemExit:
                continue
            if n1 not in pos or n2 not in pos:
                continue
            x1, y1 = pos[n1]
            x2, y2 = pos[n2]
            canvas.create_line(x1, y1, x2, y2, fill="#8a94a6", width=2)
            canvas.create_text(
                x1 + (x2 - x1) * 0.22, y1 + (y2 - y1) * 0.22,
                text=f"{a1}/{p1}", font=("Consolas", 8), fill="#64748b",
            )
            canvas.create_text(
                x1 + (x2 - x1) * 0.78, y1 + (y2 - y1) * 0.78,
                text=f"{a2}/{p2}", font=("Consolas", 8), fill="#64748b",
            )

        for name, node in nodes.items():
            x, y = pos[name]
            colors = TOPO_COLORS[_classify_template(node.get("template", ""))]
            canvas.create_rectangle(
                x - 40, y - 26, x + 40, y + 26,
                fill=colors["fill"], outline=colors["outline"], width=2,
            )
            canvas.create_text(x, y - 6, text=name, font=("Segoe UI", 10, "bold"))
            canvas.create_text(
                x, y + 12, text=node.get("template", ""), font=("Consolas", 8), fill="#667085"
            )

        self.topo_status.config(
            text=f"{len(nodes)} nodes / {len(links)} links", foreground="#0f9d78"
        )

    # --- command execution ---

    def _run_in_thread(self, func, args, on_done=None):
        self.output.delete("1.0", "end")

        def worker():
            writer = QueueWriter(self.queue)
            with redirect_stdout(writer), redirect_stderr(writer):
                try:
                    func(args)
                except requests.exceptions.ConnectionError as e:
                    self.queue.put(
                        "\n[エラー] GNS3サーバーに接続できません。"
                        "サーバーが起動しているか、設定ファイルの接続先(URL/ポート)が"
                        f"正しいか確認してください。\n詳細: {e}\n"
                    )
                except SystemExit as e:
                    self.queue.put(f"\n[エラー] {e}\n")
                except Exception as e:
                    self.queue.put(f"\n[例外] {e}\n")
            if on_done:
                self.root.after(0, on_done)

        threading.Thread(target=worker, daemon=True).start()

    def _fetch_projects_async(self, on_success):
        """バックグラウンドでプロジェクト一覧を取得し、成功時のみメインスレッドで on_success(projects) を呼ぶ。"""
        config_arg = self.config_var.get() or None

        def worker():
            try:
                base, auth = load_config(config_arg)
                res = requests.get(f"{base}/projects", auth=auth)
                res.raise_for_status()
                projects = sorted(res.json(), key=lambda p: p["name"])
            except SystemExit as e:
                self.queue.put(f"\n[エラー] {e}\n")
                return
            except requests.exceptions.ConnectionError as e:
                self.queue.put(
                    "\n[エラー] GNS3サーバーに接続できません。"
                    "サーバーが起動しているか、設定ファイルの接続先(URL/ポート)が"
                    f"正しいか確認してください。\n詳細: {e}\n"
                )
                return
            except Exception as e:
                self.queue.put(f"\n[エラー] プロジェクト一覧の取得に失敗しました: {e}\n")
                return
            self.root.after(0, lambda: on_success(projects))

        threading.Thread(target=worker, daemon=True).start()

    def _poll_queue(self):
        while True:
            try:
                s = self.queue.get_nowait()
            except queue.Empty:
                break
            self.output.insert("end", s)
            self.output.see("end")
        self.root.after(100, self._poll_queue)

    def run_deploy(self):
        args = SimpleNamespace(
            config=self.config_var.get() or None,
            topology=self.topology_var.get(),
            no_start=self.no_start_var.get(),
            no_config=self.no_config_var.get(),
            template_map=self.template_map_var.get() or None,
        )
        self._run_in_thread(cmd_deploy, args)

    def run_configure(self):
        args = SimpleNamespace(
            config=self.config_var.get() or None,
            topology=self.topology_var.get(),
        )
        self._run_in_thread(cmd_configure, args)

    def refresh_list_tree(self):
        self._fetch_projects_async(self._set_list_tree)

    def _set_list_tree(self, projects):
        self.list_tree.delete(*self.list_tree.get_children())
        for p in projects:
            self.list_tree.insert("", "end", values=(p["name"], p["status"], p["project_id"]))
        self.queue.put(f"\nプロジェクト一覧を更新しました ({len(projects)}件)\n")

    def destroy_selected_from_list(self):
        selected = self.list_tree.selection()
        if not selected:
            messagebox.showinfo("Destroy", "削除するプロジェクトを選択してください。")
            return
        name = self.list_tree.item(selected[0], "values")[0]
        if not messagebox.askyesno(
            "Destroy確認",
            f"プロジェクト '{name}' を削除します。よろしいですか?\n"
            "(全ノードを停止した上でプロジェクトごと削除され、元に戻せません)",
        ):
            return
        args = SimpleNamespace(config=self.config_var.get() or None, name=name)
        self._run_in_thread(cmd_destroy, args, on_done=self.refresh_list_tree)

    def show_selected_status(self):
        selected = self.list_tree.selection()
        if not selected:
            messagebox.showinfo("Status", "状態を表示するプロジェクトを選択してください。")
            return
        name = self.list_tree.item(selected[0], "values")[0]
        args = SimpleNamespace(config=self.config_var.get() or None, name=name)
        self._run_in_thread(cmd_status, args)

    def run_templates(self):
        args = SimpleNamespace(config=self.config_var.get() or None)
        self._run_in_thread(cmd_templates, args)

    # --- コンフィグ保存 (backup) ---

    def refresh_backup_projects(self, select=None):
        def on_success(projects):
            names = [p["name"] for p in projects]
            self.backup_project_combo["values"] = names
            current = select or self.backup_project_var.get()
            if current in names:
                self.backup_project_var.set(current)
            elif names:
                # 起動中(opened)のプロジェクトを優先して初期選択する
                opened = [p["name"] for p in projects if p.get("status") == "opened"]
                self.backup_project_var.set((opened or names)[0])
            self.queue.put(f"\nプロジェクト一覧を取得しました ({len(names)}件)\n")
            self.refresh_backup_nodes()

        self._fetch_projects_async(on_success)

    def refresh_backup_nodes(self):
        project_name = self.backup_project_var.get()
        if not project_name:
            return
        config_arg = self.config_var.get() or None

        def worker():
            try:
                base, auth = load_config(config_arg)
                projects = requests.get(f"{base}/projects", auth=auth).json()
                project = next((p for p in projects if p["name"] == project_name), None)
                if project is None:
                    self.queue.put(f"\n[エラー] プロジェクト '{project_name}' が見つかりません\n")
                    return
                pid = project["project_id"]
                if project.get("status") != "opened":
                    # 一覧表示のためだけにサーバー側でプロジェクトを開くことはしない
                    self.queue.put(
                        f"\n'{project_name}' は閉じています (status={project.get('status')})。"
                        "起動中のプロジェクトのみコンフィグ・ログを保存できます。\n"
                    )
                    self.root.after(0, lambda: self._set_backup_nodes([]))
                    return
                nodes = requests.get(f"{base}/projects/{pid}/nodes", auth=auth).json()
                templates = {
                    t["template_id"]: t.get("name", "")
                    for t in requests.get(f"{base}/templates", auth=auth).json()
                }
            except SystemExit as e:
                self.queue.put(f"\n[エラー] {e}\n")
                return
            except requests.exceptions.ConnectionError as e:
                self.queue.put(
                    "\n[エラー] GNS3サーバーに接続できません。"
                    "サーバーが起動しているか、設定ファイルの接続先(URL/ポート)が"
                    f"正しいか確認してください。\n詳細: {e}\n"
                )
                return
            except Exception as e:
                self.queue.put(f"\n[エラー] ノード一覧の取得に失敗しました: {e}\n")
                return

            rows = []
            for n in sorted(nodes, key=lambda n: n["name"]):
                tname = templates.get(n.get("template_id"), "")
                kind = detect_config_kind(n, tname)
                if kind is None:
                    log_kind = detect_log_kind(n, tname)
                    kind = f"{log_kind} (ログのみ)" if log_kind else "対象外"
                console = f"{n.get('console_host')}:{n.get('console')}" if n.get("console") else "-"
                rows.append((n["name"], n.get("status", ""), kind, tname or n.get("node_type", ""), console))
            self.root.after(0, lambda: self._set_backup_nodes(rows))

        threading.Thread(target=worker, daemon=True).start()

    def _set_backup_nodes(self, rows):
        self.backup_tree.delete(*self.backup_tree.get_children())
        for row in rows:
            self.backup_tree.insert("", "end", values=row)
        ready = sum(1 for r in rows if r[1] == "started" and r[2] != "対象外")
        self.backup_result_label.config(
            text=f"{len(rows)} ノード (取得可能: {ready})", foreground="#0f9d78"
        )

    def open_backup_for_selected(self):
        selected = self.list_tree.selection()
        if not selected:
            messagebox.showinfo("コンフィグ保存", "プロジェクトを選択してください。")
            return
        name = self.list_tree.item(selected[0], "values")[0]
        self.notebook.select(self.backup_frame)
        self.refresh_backup_projects(select=name)

    def browse_backup_dir(self):
        path = filedialog.askdirectory(title="保存先フォルダを選択", initialdir=self.backup_dir_var.get())
        if path:
            self.backup_dir_var.set(path)

    def open_backup_dir(self):
        path = Path(self._last_backup_dir or self.backup_dir_var.get())
        if not path.exists():
            messagebox.showinfo("フォルダを開く", f"フォルダがまだありません:\n{path}")
            return
        os.startfile(path)

    def run_backup(self):
        self._run_collect(
            cmd_backup,
            junos_format="set" if self.backup_junos_format_var.get() == "set形式" else "text",
            no_status=not self.backup_status_var.get(),
        )

    def run_logs(self):
        self._run_collect(cmd_logs, lines=None)

    def _run_collect(self, func, **options):
        """選択中のプロジェクト・ノードに対して cmd_backup / cmd_logs を実行する。"""
        project_name = self.backup_project_var.get()
        if not project_name:
            messagebox.showinfo("コンフィグ・ログ保存", "プロジェクトを選択してください (「一覧を更新」で取得)。")
            return
        nodes = [self.backup_tree.item(i, "values")[0] for i in self.backup_tree.selection()]
        args = SimpleNamespace(
            config=self.config_var.get() or None,
            name=project_name,
            output=self.backup_dir_var.get() or None,
            nodes=",".join(nodes) or None,
            enable_password=self.backup_enable_pw_var.get() or None,
            junos_user=self.backup_junos_user_var.get() or "root",
            junos_password=self.backup_junos_pw_var.get() or None,
            parallel=6,
            **options,
        )
        buttons = (self.backup_button, self.logs_button)
        for button in buttons:
            button.config(state="disabled")
        self._last_backup_dir = None
        self.backup_result_label.config(text="取得中... (Junos は1台あたり1分ほどかかります)",
                                        foreground="#c9820a")

        def job(a):
            self._last_backup_dir = func(a)

        def done():
            for button in buttons:
                button.config(state="normal")
            if self._last_backup_dir:
                self.backup_result_label.config(
                    text=f"保存しました: {Path(self._last_backup_dir).resolve()}", foreground="#0f9d78"
                )
            else:
                self.backup_result_label.config(
                    text="保存できたノードはありません (出力欄を確認してください)", foreground="#b3261e"
                )

        self._run_in_thread(job, args, on_done=done)


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()

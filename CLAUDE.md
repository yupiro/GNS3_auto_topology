# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

`gns3lab` is a containerlab-style CLI (and Tkinter GUI) for driving a GNS3 server's REST API: define a topology in YAML, then `deploy` / `configure` / `destroy` it. All logic lives in `src/gns3lab/`:

- `cli.py` — argparse entrypoint and all subcommands (`deploy`, `configure`, `destroy`, `list`, `status`, `backup`, `logs`, `templates`). Talks to the GNS3 v2 REST API directly via `requests` (no SDK/wrapper).
- `config.py` — loads the two environment-specific YAML files (see below); fails fast with a Japanese error message if either is missing.
- `console.py` — a minimal hand-rolled Telnet client (`MiniTelnet`) used to push CLI config into nodes after boot, and to pull running config + state back out (`fetch_node_config`), since the GNS3 REST API has no config-injection or config-export endpoint. Uses expect-style prompt matching, not `telnetlib` (removed in Python 3.13).
- `gui.py` — Tkinter GUI wrapping the same subcommands in tabs (topology editor+deploy, project manager, templates, template-map editor), streaming subprocess output to a log pane.

## Commands

```
pip install -e .              # install (editable); entry points: gns3lab, gns3lab-gui
gns3lab templates              # list available GNS3 server templates + port/adapter layout
gns3lab deploy <topology.yml>  # create project, nodes, links, start nodes, push configs
gns3lab configure <topology.yml>  # re-push config: into an already-deployed project's running nodes
gns3lab destroy <name|topology.yml>  # stop + delete a project (by name, project_id, or topology file)
gns3lab list                   # list all projects on the server
gns3lab status <name>          # show one project's nodes/links as currently reported by the server
gns3lab backup <name|topology.yml> [-o DIR] [--nodes A,B] [--junos-password PW]  # save running config + state of started nodes as text files
gns3lab logs <name|topology.yml> [-o DIR] [--nodes A,B] [--lines N]  # save device logs, one text file per node
gns3lab-gui                    # same subcommands via a Tkinter GUI
```

There is no test suite, linter, or build step configured in this repo (no `tests/`, no lint config). Verify changes by running the relevant `gns3lab` subcommand against a real or test GNS3 server.

Windows exe packaging (no Python required on target machine):
```
pyinstaller --onefile --name gns3lab --paths src scripts/build_entry.py
pyinstaller --onefile --windowed --name gns3lab-gui --paths src scripts/build_gui_entry.py
```

## Architecture / key concepts

**Two required, git-ignored, per-environment config files** — both must exist and be recreated on every machine this is cloned to; there is no fallback and missing/misconfigured entries are hard errors, not warnings:

- `gns3lab_config.yml` (from `.example`): GNS3 server `base` URL + `user`/`password` for HTTP basic auth.
- `gns3lab_templates.yml` (from `.example`): maps the **role names** used in topology YAML's `template:` field to the **actual template names** registered on that specific GNS3 server (e.g. `ios-router: c3725`). This indirection exists because template availability/naming differs per GNS3 server (Dynamips IOS images, QEMU appliances, etc. must be imported separately by whoever owns that server). `deploy` resolves role name → real template name → `template_id` via `resolve_template_name()`, and stops with an error if the role isn't in the map or the resolved template isn't on the server.

**Topology YAML schema** (see `examples/`): top-level `name`, `nodes` (name → `template` role, `x`/`y`, optional `config`, `compute_id`, `platform`, `enable_password`/`username`/`password`), `links` (list of 2-element `["Node:adapter/port", "Node:adapter/port"]` pairs, parsed by `ENDPOINT_RE`), optional `notes` (text annotations rendered as SVG drawings via `create_drawings`/`build_text_drawing_svg` — note the Japanese-font handling and the literal-`\n`-in-`<text>` workaround for GNS3's SVG drawing quirk).

**Config auto-push is Telnet-based and node-type-specific** (`console.py`): the GNS3 API has no "push config" endpoint, so `push_node_config` dispatches on `node_type`/`platform`:
- `dynamips`/`iou` → `_push_ios_config`: waits for boot prompt (up to 180s), `enable` (with optional password), `configure terminal`, line-by-line config, `end`, `write memory`.
- `vpcs` → `_push_vpcs_config`: waits for `>` prompt, pushes lines directly (no config mode).
- `qemu` with `platform: sonic` → `_push_sonic_vtysh_config`: SONiC-VS boots many Docker containers (up to 300s wait), needs `login`/`Password` auth (default `admin`/`YourPaSsWoRd`) into a bash shell, then `vtysh` → `configure terminal`. Only vtysh/FRR routing config is supported this way — `config_db` settings (interface IPs, VLANs) are out of scope and must be done manually.
- Anything else: skipped with a per-node warning, not a hard failure — one node's push failure/skip never blocks others (see `push_configs` in `cli.py`).

**`deploy` vs `configure`**: `deploy` always creates a brand-new project and fails if one with the same `name` already exists (must `destroy` first). `configure` looks up an existing project by the topology's `name`, fetches its live node list from the server, and re-pushes `config:` blocks only — it does not touch topology/nodes/links.

**`backup` pulls config over the console, not the API**: `detect_config_kind` picks `ios` (dynamips/iou, or QEMU IOSv/CSR by template name), `junos` (QEMU, template name matches junos/vsrx/vmx...) or `sonic`; anything else is skipped. Output is `<outdir>/<project>_<YYYYmmdd_HHMMSS>/<node>_<date>_<time>.txt` plus `..._status.txt` (commands in `STATUS_COMMANDS`). Nodes are fetched in parallel because the Junos serial console is slow (~25 lines/s, ~1 min per node with status). Gotchas handled in `console.py`: Junos treats CR and LF as two Enters, so Junos commands are sent with CR only; output collection ends only at a line exactly equal to the prompt *after* the command echo (Junos re-prints the prompt before echoing); login success is judged by the last line, since "Last login:" contains "login:"; sessions the tool logged into are logged out again in `finally`.

**`logs` shares `backup`'s machinery** (`_collect_from_nodes` in `cli.py`, `_node_session` in `console.py`) but uses `detect_log_kind`, which additionally supports `docker` nodes by tailing `*.log` files through the aux console. Nodes with nothing to collect raise `LogUnavailable` and are skipped, not failed.

**`status`/`list` read live server state**, not the local YAML — useful for inspecting manually-modified projects or debugging a partially-failed `deploy`.

## Documentation

`docs/` contains design docs (基本設計書/詳細設計書) and guides for specific example topologies in `examples/` (WAN redundancy, IPsec+GRE+OSPF, NAT, VXLAN/EVPN, three-site DC interconnect with Zabbix monitoring, free appliance usage notes). When modifying or extending an example topology, check whether a matching doc in `docs/` needs updating too — the README links each example to its design doc.

#!/usr/bin/env python3
"""Zero-dependency stdlib ACP (Agent Client Protocol) worker client (agent-offload v1.7 / #9).

Leaf module (imports only stdlib + `platform_io` + `catalog`). Never imports
`backends`, `runner`, `jobs`, `offload`, `mcp_server`, or `ui`.

Key invariants:
1. Declarative agent registry (`agents.json` + optional user `config.json` overrides)
   with explicit `model_control: "acp_set_model" | "cli_flag" | "none"`.
2. Strict fail-closed cheap-model gate:
   - Target model checked against forbidden/flagship models before Turn 1.
   - Model switching supports both modern ACP `session/set_config_option`
     (`category=="model"` / `id=="model"`) and `session/set_model`, with
     mandatory read-back verification before Turn 1 AND post-Turn-1 `usage` check.
   - `model_control == "none"` agents never auto-enter cheap pools and are rejected
     fail-closed under active hard budget caps when the model is unmetered.
3. Layer-2 Defense-in-Depth permission interception (`session/request_permission`)
   enforcing `SceneSpec.trust` (`read`, `scoped-write`, `external`) alongside
   mandatory Layer-3 post-run workspace snapshots in `runner.py`.
4. Cross-platform stdio JSON-RPC over `platform_io.PipeStreamPump` +
   `platform_io.terminate_process_tree` (100% Ubuntu/macOS/Windows safe).
"""

from __future__ import annotations

import json
import os
import pathlib
import queue
import re
import shutil
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import catalog
import platform_io

PLUGIN_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_AGENTS_PATH = PLUGIN_ROOT / "agents.json"

VALID_MODEL_CONTROLS = frozenset({"acp_set_model", "cli_flag", "none"})
ACP_PROTOCOL_VERSION = 1

_SENSITIVE_PATH_RE = re.compile(
    r"(?:^|/)(?:\.ssh|\.aws|\.gnupg|\.kube|\.netrc|\.npmrc|\.pypirc|\.git-credentials)(?:/|$)"
    r"|(?:^|/)\.env(?:\.[^/]+)?$"
    r"|(?:^|/)(?:credentials|secrets)\.json$"
    r"|^/etc/(?:shadow|passwd|sudoers)$"
    r"|\.(?:pem|key|p12|pfx)$"
    r"|id_(?:rsa|ed25519|ecdsa|dsa)$",
    re.IGNORECASE,
)

_BENIGN_FD_DUP_RE = re.compile(r"\b(?:2\s*>\s*(?:&1|/dev/null)|1\s*>\s*&2)\b")
_MUTATING_CMD_RE = re.compile(
    r"(?:^|[;&|]\s*|\s)(?:"
    r"rm|rmdir|mv|cp|chmod|chown|touch|mkdir|truncate|dd|tee|patch|install|"
    r"del|erase|ren|rename|move|copy|xcopy|robocopy|rd|md|"
    r"sed\s+-i|perl\s+-i|python3?\s+[^\n]*(?:-c\b|<<)|node\s+[^\n]*(?:-e|--eval|<<)|ruby\s+[^\n]*(?:-e\b|<<)|"
    r"git(?:\s+(?:-[Cc]\s+\S+|--git-dir(?:=\S+|\s+\S+)|--work-tree(?:=\S+|\s+\S+)|--no-optional-locks))*\s+"
    r"(?:add|commit|push|pull|merge|rebase|checkout|switch|reset|clean|apply|cherry-pick|revert|stash|rm|mv|"
    r"branch(?:\s+[^\n;&|]*?)?\s+(?:-[a-zA-Z]*[dDmMcCfu][a-zA-Z]*|--(?:delete|move|copy|force|set-upstream-to|unset-upstream|edit-description)))|"
    r"npm\s+(?:install|i|ci|uninstall|publish)|pip3?\s+(?:install|uninstall)"
    r")\b|(?:^|[^<])>{1,2}",
    re.IGNORECASE,
)

_WRITE_TOOL_KINDS = frozenset({"edit", "write", "delete", "move"})
_READ_TOOL_KINDS = frozenset({"read", "search", "think"})
_NETWORK_TOOL_KINDS = frozenset({"fetch", "web", "network"})


class AcpError(RuntimeError):
    """Base error for ACP protocol/transport failures."""


class AcpPolicyError(ValueError):
    """Fail-closed policy violation (flagship model, model mismatch, unverified read-back, budget)."""


@dataclass(frozen=True)
class AcpAgentSpec:
    id: str
    command: tuple[str, ...]
    model_control: str = "none"
    model_flag: tuple[str, ...] = ()
    read_back_support: str = "none"
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "command": list(self.command),
            "model_control": self.model_control,
            "model_flag": list(self.model_flag),
            "read_back_support": self.read_back_support,
            "notes": self.notes,
        }


# ---------------------------------------------------------------------------
# Declarative Registry (`agents.json` + user config overrides)
# ---------------------------------------------------------------------------

def _parse_agent_entry(raw: dict[str, Any]) -> AcpAgentSpec | None:
    if not isinstance(raw, dict):
        return None
    agent_id = str(raw.get("id") or "").strip()
    raw_cmd = raw.get("command")
    if isinstance(raw_cmd, str) and raw_cmd.strip():
        cmd = tuple(platform_io.split_cli_command(raw_cmd.strip()))
    elif isinstance(raw_cmd, list) and raw_cmd:
        cmd = tuple(str(x) for x in raw_cmd if str(x))
    else:
        return None
    if not agent_id or not cmd:
        return None
    mc = str(raw.get("model_control") or "none").strip()
    if mc not in VALID_MODEL_CONTROLS:
        mc = "none"
    raw_flag = raw.get("model_flag")
    if isinstance(raw_flag, list):
        mflag = tuple(str(x) for x in raw_flag if str(x))
    elif isinstance(raw_flag, str) and raw_flag.strip():
        mflag = tuple(platform_io.split_cli_command(raw_flag.strip()))
    else:
        mflag = ()
    return AcpAgentSpec(
        id=agent_id,
        command=cmd,
        model_control=mc,
        model_flag=mflag,
        read_back_support=str(raw.get("read_back_support") or "none").strip(),
        notes=str(raw.get("notes") or "").strip(),
    )


def load_acp_registry(
    *,
    registry_path: pathlib.Path | None = None,
    user_config: dict[str, Any] | None = None,
) -> dict[str, AcpAgentSpec]:
    """Load built-in `agents.json` merged with optional user `config.backends.acp.agents`."""
    path = registry_path or DEFAULT_AGENTS_PATH
    specs: dict[str, AcpAgentSpec] = {}
    if path.is_file():
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            for item in (data.get("agents") or []) if isinstance(data, dict) else []:
                parsed = _parse_agent_entry(item)
                if parsed is not None:
                    specs[parsed.id] = parsed
        except (OSError, json.JSONDecodeError):
            pass

    cfg = user_config if isinstance(user_config, dict) else {}
    acp_cfg = (cfg.get("backends") or {}).get("acp") if isinstance(cfg.get("backends"), dict) else None
    if isinstance(acp_cfg, dict):
        user_agents = acp_cfg.get("agents")
        if isinstance(user_agents, list):
            for item in user_agents:
                parsed = _parse_agent_entry(item)
                if parsed is not None:
                    specs[parsed.id] = parsed
        elif isinstance(user_agents, dict):
            for aid, item in user_agents.items():
                if isinstance(item, dict):
                    merged = {"id": aid, **item}
                    parsed = _parse_agent_entry(merged)
                    if parsed is not None:
                        specs[parsed.id] = parsed
    return specs


def _resolve_binary(exe: str) -> str | None:
    if not exe:
        return None
    expanded = os.path.expanduser(exe)
    if os.path.sep in expanded or (os.path.altsep and os.path.altsep in expanded):
        if os.path.isfile(expanded):
            return expanded
        return None
    found = shutil.which(expanded)
    if found:
        return found
    # Common local install fallbacks matching backends.py
    for root in ("~/.opencode/bin", "~/.kimi-code/bin", "~/.local/bin"):
        cand = os.path.expanduser(os.path.join(root, expanded))
        candidates = [cand]
        if platform_io.is_windows() and not os.path.splitext(cand)[1]:
            candidates.extend(cand + ext for ext in (".exe", ".cmd", ".bat"))
        for c in candidates:
            if os.path.isfile(c):
                return c
    return None


def resolve_acp_agent(
    *,
    agent_id: str | None = None,
    user_config: dict[str, Any] | None = None,
    registry_path: pathlib.Path | None = None,
    allow_none_control: bool = True,
) -> tuple[AcpAgentSpec | None, str | None]:
    """Resolve the active ACP agent spec and its executable binary path.

    When no explicit agent id is specified, auto-picks ONLY an installed agent
    with ``model_control != "none"`` (never auto-selecting uncontrolled agents).
    """
    specs = load_acp_registry(registry_path=registry_path, user_config=user_config)
    cfg = user_config if isinstance(user_config, dict) else {}
    acp_cfg = (cfg.get("backends") or {}).get("acp") if isinstance(cfg.get("backends"), dict) else None
    configured_id = str(acp_cfg.get("agent") or "").strip() if isinstance(acp_cfg, dict) else ""
    env_id = os.environ.get("OFFLOAD_ACP_AGENT", "").strip()

    explicit = (agent_id or "").strip() or env_id or configured_id
    if explicit:
        spec = specs.get(explicit)
        if spec is None:
            return None, None
        if not allow_none_control and spec.model_control == "none":
            return None, None
        resolved_exe = _resolve_binary(spec.command[0])
        return spec, resolved_exe

    # Auto-pick: strictly require installed binary AND model_control != "none"
    for spec in specs.values():
        if spec.model_control == "none":
            continue
        resolved_exe = _resolve_binary(spec.command[0])
        if resolved_exe:
            return spec, resolved_exe
    return None, None


def acp_backend_available(
    *,
    user_config: dict[str, Any] | None = None,
    registry_path: pathlib.Path | None = None,
) -> tuple[bool, AcpAgentSpec | None, str | None]:
    """Return ``(available, spec, resolved_binary)`` for backend discovery."""
    spec, exe = resolve_acp_agent(user_config=user_config, registry_path=registry_path)
    return bool(spec and exe), spec, exe


# ---------------------------------------------------------------------------
# Cheap-Model Read-Back Verification & Unmetered Budget Gate
# ---------------------------------------------------------------------------

def is_unmetered_model(model: str | None, user_config: dict[str, Any] | None = None) -> bool:
    """Return True when `model` has no known metered pricing (and is not a known local zero-cost model)."""
    if not model or not str(model).strip():
        return True
    info = catalog.lookup_model(str(model), user_config)
    if info is None:
        return True
    if info.get("family") == "local":
        return False  # known free local model (ollama/llama3/etc.)
    pricing = info.get("cost_per_1m")
    if not isinstance(pricing, dict):
        return True
    return float(pricing.get("input") or 0) <= 0 and float(pricing.get("output") or 0) <= 0


def check_acp_budget_and_control_gate(
    spec: AcpAgentSpec,
    *,
    model: str | None,
    has_hard_budget: bool,
    user_config: dict[str, Any] | None = None,
) -> None:
    """Reject `model_control == 'none'` + unmetered runs when a hard budget cap is active."""
    if has_hard_budget and spec.model_control == "none" and is_unmetered_model(model, user_config):
        raise AcpPolicyError(
            f"[ACP_UNMETERED_BUDGET_BLOCK] ACP agent '{spec.id}' has model_control='none' and "
            f"model {model!r} is unmetered while a hard budget cap is active. "
            "Use an ACP agent with model_control='acp_set_model'/'cli_flag' and a metered model."
        )


def _normalize_model_id(raw: str | None) -> str:
    return str(raw or "").strip().lower()


def models_match(requested: str, actual: str) -> bool:
    """Strict match between requested target model and ACP read-back model ID.

    Accepts exact case-insensitive match, or suffix match after `/` ONLY when
    the requested model omitted a provider prefix (e.g. requested `deepseek-chat`
    and server reports `deepseek/deepseek-chat`), or vice versa when the server
    omits the provider prefix (`magpie/deepseek-chat` -> `deepseek-chat`).
    Never accepts an unrelated model or a prefix/variant mismatch (`gpt-5` vs `gpt-5-pro`).
    """
    req = _normalize_model_id(requested)
    act = _normalize_model_id(actual)
    if not req or not act:
        return False
    if req == act:
        return True
    if "/" not in req and "/" in act:
        return act.rsplit("/", 1)[-1] == req
    if "/" in req and "/" not in act:
        return req.rsplit("/", 1)[-1] == act
    return False


def _is_model_forbidden(
    model_id: str,
    *,
    is_forbidden_fn: Callable[[str], Any] | None = None,
    user_config: dict[str, Any] | None = None,
) -> bool:
    if is_forbidden_fn is not None:
        res = is_forbidden_fn(model_id)
        if res[0] if isinstance(res, tuple) else bool(res):
            return True
    info = catalog.lookup_model(model_id, user_config)
    return bool(info and info.get("tier") == "brain")


def extract_readback_model(payload: Any) -> str | None:
    """Extract active model ID from ACP `session/new`, `session/set_*`, `session/update`, or `usage`."""
    if not isinstance(payload, dict):
        return None
    # 1. Direct fields (`session/set_model` or `usage` or `current_model_update`)
    for key in ("currentModelId", "modelId", "model"):
        val = payload.get(key)
        if isinstance(val, str) and val.strip():
            return val.strip()
    # 2. `models.currentModelId` (ACP session/new draft schema)
    models_obj = payload.get("models")
    if isinstance(models_obj, dict):
        for key in ("currentModelId", "current_model_id", "modelId"):
            val = models_obj.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    # 3. `configOptions` array (ACP v1 standard, e.g. `opencode acp`)
    cfg_opts = payload.get("configOptions")
    if isinstance(cfg_opts, list):
        for opt in cfg_opts:
            if not isinstance(opt, dict):
                continue
            if opt.get("category") == "model" or opt.get("id") == "model":
                cur = opt.get("currentValue") or opt.get("value")
                if isinstance(cur, str) and cur.strip():
                    return cur.strip()
    # 4. Nested `usage` / `_meta` / `update`
    for nested_key in ("usage", "_meta", "update"):
        nested = payload.get(nested_key)
        if isinstance(nested, dict):
            found = extract_readback_model(nested)
            if found:
                return found
    return None


def _find_model_config_option_id(session_new_result: dict[str, Any]) -> str | None:
    cfg_opts = session_new_result.get("configOptions")
    if not isinstance(cfg_opts, list):
        return None
    for opt in cfg_opts:
        if isinstance(opt, dict) and (opt.get("category") == "model" or opt.get("id") == "model"):
            oid = str(opt.get("id") or "").strip()
            if oid:
                return oid
    return None


def verify_readback_model(
    *,
    requested_model: str | None,
    readback_model: str | None,
    model_control: str,
    allow_brain: bool,
    is_forbidden_fn: Callable[[str], bool] | None = None,
    user_config: dict[str, Any] | None = None,
    stage: str = "pre_turn",
) -> str | None:
    """Fail-closed verification of ACP read-back model before Turn 1 or after usage report."""
    if readback_model and not allow_brain:
        if _is_model_forbidden(readback_model, is_forbidden_fn=is_forbidden_fn, user_config=user_config):
            raise AcpPolicyError(
                f"[ACP_FLAGSHIP_MODEL_BLOCKED] ACP agent reported forbidden/flagship model "
                f"{readback_model!r} at {stage} (requested {requested_model!r}). "
                "Refusing to burn flagship quota (pass allow_brain=True only if intentional)."
            )

    if model_control in ("acp_set_model", "cli_flag") and requested_model:
        if not readback_model:
            raise AcpPolicyError(
                f"[ACP_MODEL_UNVERIFIED] ACP agent did not report a read-back model ID at {stage} "
                f"(requested {requested_model!r}); aborting fail-closed to prevent silent flagship fallback."
            )
        if not models_match(requested_model, readback_model):
            raise AcpPolicyError(
                f"[ACP_MODEL_MISMATCH] ACP agent read-back model {readback_model!r} does not match "
                f"requested cheap model {requested_model!r} at {stage}; aborting fail-closed."
            )
    return readback_model


# ---------------------------------------------------------------------------
# Layer-2 Defense-in-Depth Permission Interception (`session/request_permission`)
# ---------------------------------------------------------------------------

def _norm_slash(p: str) -> str:
    return str(p or "").replace("\\", "/")


def _is_sensitive_path(raw_path: str) -> bool:
    return bool(_SENSITIVE_PATH_RE.search(_norm_slash(raw_path)))


def _is_inside_root(target: pathlib.Path, root: pathlib.Path) -> bool:
    try:
        target.resolve().relative_to(root.resolve())
        return True
    except (ValueError, OSError):
        return False


def _extract_permission_paths(tool_call: dict[str, Any]) -> list[str]:
    paths: list[str] = []
    locations = tool_call.get("locations")
    if isinstance(locations, list):
        for loc in locations:
            if isinstance(loc, dict) and isinstance(loc.get("path"), str) and loc["path"].strip():
                paths.append(loc["path"].strip())
            elif isinstance(loc, str) and loc.strip():
                paths.append(loc.strip())
    raw_in = tool_call.get("rawInput")
    if isinstance(raw_in, dict):
        for key in ("path", "file_path", "filePath", "file", "target", "target_file", "filename", "dest", "destination"):
            val = raw_in.get(key)
            if isinstance(val, str) and val.strip():
                paths.append(val.strip())
        for list_key in ("paths", "files", "file_paths", "targets"):
            vals = raw_in.get(list_key)
            if isinstance(vals, list):
                for item in vals:
                    if isinstance(item, str) and item.strip():
                        paths.append(item.strip())
    return paths


def _extract_permission_command(tool_call: dict[str, Any]) -> str:
    raw_in = tool_call.get("rawInput")
    if isinstance(raw_in, dict):
        for key in ("command", "cmd", "commandLine", "CommandLine", "script"):
            val = raw_in.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    return str(tool_call.get("title") or "").strip()


def evaluate_permission_request(
    params: dict[str, Any],
    *,
    trust: str,
    access: str,
    cwd: str,
    declared_scope: list[str] | None = None,
    allow_external: bool = False,
) -> tuple[bool, str]:
    """Decide Layer-2 allow/deny for an ACP `session/request_permission` request.

    Returns ``(allowed, reason)``. Always paired with mandatory Layer-3 post-run
    workspace snapshot auditing in `runner.py`.
    """
    tool_call = params.get("toolCall") if isinstance(params.get("toolCall"), dict) else {}
    kind = str(tool_call.get("kind") or "other").strip().lower()
    title = str(tool_call.get("title") or "").strip()
    paths = _extract_permission_paths(tool_call)
    cmd_text = _extract_permission_command(tool_call)
    cwd_path = pathlib.Path(cwd).resolve()

    # 1. Sensitive credential paths are ALWAYS blocked across every trust tier
    for p in paths:
        if _is_sensitive_path(p):
            return False, f"sensitive path blocked: {p}"
    if cmd_text and _is_sensitive_path(cmd_text):
        return False, f"sensitive path in command blocked: {cmd_text[:80]}"

    # 2. External/network tools require trust=='external' AND allow_external=True
    is_network = kind in _NETWORK_TOOL_KINDS or any(
        tok in title.lower() for tok in ("webfetch", "web_fetch", "websearch", "web_search", "http_request")
    )
    if is_network:
        if trust == "external" and allow_external:
            return True, "external tool allowed"
        return False, f"external/network tool '{kind or title}' requires allow_external=True"

    # 3. Classify write/mutating vs execute vs read
    is_write = kind in _WRITE_TOOL_KINDS or any(
        tok in title.lower() for tok in ("write", "edit", "delete", "remove", "apply_patch", "multiedit")
    )
    is_exec = kind == "execute" or any(tok in title.lower() for tok in ("bash", "shell", "exec", "terminal", "command"))

    # Read-only scenes (including external read scenes)
    if access == "read" or trust == "read":
        if is_write:
            return False, f"read-only scene denies write tool ({kind or title})"
        if is_exec:
            cleaned_cmd = _BENIGN_FD_DUP_RE.sub("", cmd_text or "")
            if not cmd_text or _MUTATING_CMD_RE.search(cleaned_cmd):
                return False, f"read-only scene denies mutating/opaque execute ({cmd_text[:80] or title})"
            return True, "read-only execute allowed"
        if kind in _READ_TOOL_KINDS:
            return True, f"read tool allowed ({kind})"
        return False, f"read-only scene denies ambiguous tool kind '{kind}' ({title})"

    # Scoped-write scenes
    if trust == "scoped-write":
        if is_write:
            if not paths:
                return False, f"scoped-write denies write tool without verifiable target path ({title})"
            scope_paths = [
                (pathlib.Path(s) if pathlib.Path(s).is_absolute() else cwd_path / s).resolve()
                for s in (declared_scope or [])
            ]
            for raw_p in paths:
                norm_p = _norm_slash(raw_p)
                if "/.git/" in f"/{norm_p}/" or norm_p.endswith("/.git") or norm_p == ".git":
                    return False, f"write to .git metadata blocked: {raw_p}"
                expanded = pathlib.Path(raw_p).expanduser()
                resolved = (expanded if expanded.is_absolute() else cwd_path / expanded).resolve()
                if not _is_inside_root(resolved, cwd_path):
                    return False, f"write outside cwd blocked: {raw_p}"
                if scope_paths:
                    in_scope = any(
                        resolved == sp or _is_inside_root(resolved, sp)
                        for sp in scope_paths
                    )
                    if not in_scope:
                        return False, f"write outside declared_scope blocked: {raw_p}"
            return True, "scoped-write path verified"
        if is_exec:
            return True, "write-scene execute allowed (Layer-3 snapshot verified)"
        if kind in _READ_TOOL_KINDS:
            return True, f"read tool allowed ({kind})"
        return True, f"write-scene tool allowed ({kind})"

    return False, f"unknown trust tier '{trust}'"


def _build_permission_reply(params: dict[str, Any], allowed: bool) -> dict[str, Any]:
    options = params.get("options") if isinstance(params.get("options"), list) else []
    wanted = ("allow_once", "allow_always") if allowed else ("reject_once", "reject_always")
    for kind in wanted:
        for opt in options:
            if isinstance(opt, dict) and str(opt.get("kind") or "") == kind and opt.get("optionId"):
                return {"outcome": {"outcome": "selected", "optionId": str(opt["optionId"])}}
    if not allowed:
        return {"outcome": {"outcome": "cancelled"}}
    if options and isinstance(options[0], dict) and options[0].get("optionId"):
        return {"outcome": {"outcome": "selected", "optionId": str(options[0]["optionId"])}}
    return {"outcome": {"outcome": "cancelled"}}


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 Stdio Transport over `platform_io.PipeStreamPump`
# ---------------------------------------------------------------------------

def _build_agent_argv(spec: AcpAgentSpec, exe_path: str, model: str | None) -> list[str]:
    argv = [exe_path, *spec.command[1:]]
    if spec.model_control == "cli_flag" and model and spec.model_flag:
        argv.extend(tok.replace("{model}", model) for tok in spec.model_flag)
    return argv


class _AcpStdioSession:
    """Line-delimited JSON-RPC 2.0 stdio transport built on `platform_io.PipeStreamPump`."""

    def __init__(self, argv: list[str], *, cwd: str, env: dict[str, str]) -> None:
        self._argv = argv
        self._next_id = 1
        self._msg_queue: queue.Queue[dict[str, Any] | None] = queue.Queue()
        self._line_buf = ""
        self._buf_lock = threading.Lock()
        self._write_lock = threading.Lock()

        group_kw = platform_io.subprocess_group_kwargs()
        self._use_pg = "start_new_session" in group_kw
        self._proc: subprocess.Popen[bytes] = subprocess.Popen(  # noqa: S603 - validated registry argv
            argv,
            cwd=cwd,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=False,
            **group_kw,
        )
        assert self._proc.stdin is not None
        assert self._proc.stdout is not None
        assert self._proc.stderr is not None

        self._out_pump = platform_io.PipeStreamPump(
            self._proc.stdout,
            name=f"acp-out-{self._proc.pid}",
            on_chunk=self._on_stdout_chunk,
        )
        self._err_pump = platform_io.PipeStreamPump(
            self._proc.stderr,
            name=f"acp-err-{self._proc.pid}",
        )

    def _on_stdout_chunk(self, chunk: str) -> None:
        with self._buf_lock:
            self._line_buf += chunk
            while "\n" in self._line_buf:
                line, self._line_buf = self._line_buf.split("\n", 1)
                stripped = line.strip()
                if not stripped:
                    continue
                try:
                    msg = json.loads(stripped)
                except json.JSONDecodeError:
                    continue
                if isinstance(msg, dict):
                    self._msg_queue.put(msg)

    def send_json(self, obj: dict[str, Any]) -> None:
        payload = (json.dumps(obj, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self._write_lock:
            if self._proc.stdin is None or self._proc.stdin.closed:
                raise AcpError("ACP stdin closed")
            try:
                self._proc.stdin.write(payload)
                self._proc.stdin.flush()
            except OSError as exc:
                raise AcpError(f"Failed writing ACP message: {exc}") from exc

    def send_request(self, method: str, params: dict[str, Any]) -> int:
        req_id = self._next_id
        self._next_id += 1
        self.send_json({"jsonrpc": "2.0", "id": req_id, "method": method, "params": params})
        return req_id

    def send_notification(self, method: str, params: dict[str, Any]) -> None:
        self.send_json({"jsonrpc": "2.0", "method": method, "params": params})

    def send_response(self, req_id: Any, result: dict[str, Any]) -> None:
        self.send_json({"jsonrpc": "2.0", "id": req_id, "result": result})

    def send_error(self, req_id: Any, code: int, message: str) -> None:
        self.send_json({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})

    def _flush_trailing_line(self) -> None:
        with self._buf_lock:
            stripped = self._line_buf.strip()
            self._line_buf = ""
        if stripped:
            try:
                msg = json.loads(stripped)
            except json.JSONDecodeError:
                return
            if isinstance(msg, dict):
                self._msg_queue.put(msg)

    def poll_message(self, timeout: float = 0.05) -> tuple[bool, dict[str, Any] | None]:
        """Return ``(got_msg, msg)``; ``(False, None)`` means timeout or EOF."""
        try:
            return True, self._msg_queue.get(timeout=max(0.01, timeout))
        except queue.Empty:
            if self._out_pump.eof:
                self._flush_trailing_line()
                try:
                    return True, self._msg_queue.get_nowait()
                except queue.Empty:
                    return False, None
            return False, None

    @property
    def eof(self) -> bool:
        return self._out_pump.eof and self._msg_queue.empty() and self._proc.poll() is not None

    def stderr_text(self) -> str:
        return self._err_pump.snapshot()

    def close(self, *, grace: float = 0.5) -> None:
        try:
            if self._proc.stdin is not None and not self._proc.stdin.closed:
                self._proc.stdin.close()
        except OSError:
            pass
        if self._proc.poll() is None:
            platform_io.terminate_process_tree(
                self._proc.pid,
                pgid=self._proc.pid if self._use_pg else None,
                proc=self._proc,
                grace=grace,
            )
        self._out_pump.stop()
        self._err_pump.stop()
        self._out_pump.join(timeout=0.3)
        self._err_pump.join(timeout=0.3)
        self._out_pump.close_stream()
        self._err_pump.close_stream()


def _extract_usage_numbers(obj: Any) -> dict[str, Any]:
    if not isinstance(obj, dict):
        return {}
    usage = obj.get("usage") if isinstance(obj.get("usage"), dict) else obj
    out: dict[str, Any] = {}
    for src, dst in (
        ("inputTokens", "input_tokens"),
        ("input_tokens", "input_tokens"),
        ("promptTokens", "input_tokens"),
        ("outputTokens", "output_tokens"),
        ("output_tokens", "output_tokens"),
        ("completionTokens", "output_tokens"),
        ("cachedReadTokens", "cache_read_tokens"),
        ("cacheReadTokens", "cache_read_tokens"),
        ("cache_read_tokens", "cache_read_tokens"),
        ("cachedWriteTokens", "cache_write_tokens"),
        ("cacheWriteTokens", "cache_write_tokens"),
        ("cache_write_tokens", "cache_write_tokens"),
    ):
        val = usage.get(src)
        if isinstance(val, (int, float)) and val >= 0:
            out[dst] = int(val)
    cost = usage.get("cost")
    if isinstance(cost, dict) and isinstance(cost.get("amount"), (int, float)):
        out["cost_usd"] = float(cost["amount"])
    elif isinstance(cost, (int, float)):
        out["cost_usd"] = float(cost)
    elif isinstance(usage.get("costUsd"), (int, float)):
        out["cost_usd"] = float(usage["costUsd"])
    elif isinstance(usage.get("cost_usd"), (int, float)):
        out["cost_usd"] = float(usage["cost_usd"])
    return out


def call_acp_backend(
    *,
    sys_prompt: str,
    user_prompt: str,
    model: str | None,
    cwd: str,
    trust: str = "read",
    access: str = "read",
    declared_scope: list[str] | None = None,
    allow_external: bool = False,
    allow_brain: bool = False,
    has_hard_budget: bool = False,
    timeout: int = 150,
    agent_id: str | None = None,
    user_config: dict[str, Any] | None = None,
    registry_path: pathlib.Path | None = None,
    is_forbidden_fn: Callable[[str], bool] | None = None,
    on_stdout_chunk: Callable[[str], None] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_event: threading.Event | None = None,
    scene_name: str = "research",
) -> dict[str, Any]:
    """Execute one worker turn over ACP stdio with fail-closed model gate & Layer-2 permissions."""
    t0 = time.monotonic()
    spec, exe_path = resolve_acp_agent(
        agent_id=agent_id,
        user_config=user_config,
        registry_path=registry_path,
    )
    if spec is None or not exe_path:
        return {
            "ok": False,
            "config_error": "No installed ACP agent available (check agents.json or OFFLOAD_ACP_AGENT).",
            "parsed": _empty_parsed(),
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    # 1. Pre-Turn-1 forbidden target model & hard-budget unmetered gates
    if model and not allow_brain:
        if _is_model_forbidden(model, is_forbidden_fn=is_forbidden_fn, user_config=user_config):
            raise AcpPolicyError(
                f"[ACP_FLAGSHIP_MODEL_BLOCKED] Target model {model!r} is forbidden/flagship "
                "(pass allow_brain=True only if intentional)."
            )
    check_acp_budget_and_control_gate(
        spec,
        model=model,
        has_hard_budget=has_hard_budget,
        user_config=user_config,
    )

    argv = _build_agent_argv(spec, exe_path, model)
    env = os.environ.copy()
    env["AGENT_OFFLOAD_DEPTH"] = "1"
    env.setdefault("NO_COLOR", "1")

    try:
        sess = _AcpStdioSession(argv, cwd=cwd, env=env)
    except OSError as exc:
        return {
            "ok": False,
            "config_error": f"Failed to spawn ACP agent '{spec.id}': {exc}",
            "parsed": _empty_parsed(),
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }

    text_chunks: list[str] = []
    warnings: list[str] = []
    permission_denials: list[str] = []
    tool_calls = 0
    turns = 0
    usage_totals: dict[str, Any] = {
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_usd": 0.0,
    }
    observed_model: str | None = None
    session_id: str | None = None
    stop_reason: str | None = None
    deadline = t0 + max(1.0, float(timeout))

    def _emit_chunk(txt: str) -> None:
        if not txt:
            return
        text_chunks.append(txt)
        if on_stdout_chunk is not None:
            try:
                on_stdout_chunk(txt)
            except Exception:
                pass

    def _handle_incoming(msg: dict[str, Any]) -> None:
        nonlocal tool_calls, observed_model
        method = msg.get("method")
        params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

        # Server -> client JSON-RPC request: Layer-2 permission interception
        if "id" in msg and method == "session/request_permission":
            allowed, reason = evaluate_permission_request(
                params,
                trust=trust,
                access=access,
                cwd=cwd,
                declared_scope=declared_scope,
                allow_external=allow_external,
            )
            if not allowed:
                permission_denials.append(reason)
                warnings.append(f"[ACP_PERMISSION_DENIED] {reason}")
            sess.send_response(msg["id"], _build_permission_reply(params, allowed))
            return

        if "id" in msg and method:
            # Unknown server->client request (e.g. fs/write_text_file when clientCapabilities={})
            sess.send_error(msg["id"], -32601, f"Unsupported client method: {method}")
            return

        if method == "session/update":
            upd = params.get("update") if isinstance(params.get("update"), dict) else params
            utype = str(upd.get("sessionUpdate") or upd.get("type") or "")
            rb = extract_readback_model(upd)
            if rb:
                observed_model = rb
            if utype in ("agent_message_chunk", "message_chunk"):
                content = upd.get("content")
                if isinstance(content, dict) and content.get("type") == "text":
                    _emit_chunk(str(content.get("text") or ""))
                elif isinstance(upd.get("text"), str):
                    _emit_chunk(upd["text"])
            elif utype == "tool_call":
                tool_calls += 1
                if on_progress is not None:
                    try:
                        on_progress({"turns": max(1, turns), "tool_calls": tool_calls, "scene": scene_name})
                    except Exception:
                        pass
            elif utype in ("usage_update", "turn_end"):
                for k, v in _extract_usage_numbers(upd).items():
                    if k == "cost_usd":
                        usage_totals[k] = max(float(usage_totals[k]), float(v))
                    else:
                        usage_totals[k] = max(int(usage_totals[k]), int(v))

    def _wait_for_response(req_id: int, step_deadline: float) -> tuple[str, dict[str, Any] | None]:
        """Wait for response `req_id`. Returns `('ok'|'timeout'|'cancelled'|'eof', msg)`."""
        while True:
            if cancel_event is not None and cancel_event.is_set():
                return "cancelled", None
            rem = step_deadline - time.monotonic()
            if rem <= 0:
                return "timeout", None
            got, msg = sess.poll_message(timeout=min(0.05, rem))
            if not got:
                if sess.eof:
                    return "eof", None
                continue
            assert msg is not None
            if msg.get("id") == req_id and ("result" in msg or "error" in msg):
                return "ok", msg
            _handle_incoming(msg)

    def _send_cancel_and_harvest() -> None:
        if session_id:
            try:
                sess.send_notification("session/cancel", {"sessionId": session_id})
            except Exception:
                pass
            grace_end = time.monotonic() + 0.4
            while time.monotonic() < grace_end and not sess.eof:
                got, msg = sess.poll_message(timeout=0.05)
                if got and msg is not None:
                    _handle_incoming(msg)

    try:
        # 2. ACP Handshake: initialize
        init_deadline = min(deadline, time.monotonic() + 15.0)
        init_id = sess.send_request(
            "initialize",
            {
                "protocolVersion": ACP_PROTOCOL_VERSION,
                "clientCapabilities": {},
                "clientInfo": {"name": "agent-offload", "version": "1.7.0"},
            },
        )
        st, init_resp = _wait_for_response(init_id, init_deadline)
        if st == "cancelled":
            return _cancelled_result(t0, text_chunks, tool_calls, usage_totals, warnings, permission_denials, observed_model, session_id)
        if st == "timeout":
            return _timeout_result(t0, f"ACP initialize timed out ({spec.id})", text_chunks, tool_calls, usage_totals, warnings, permission_denials, observed_model, session_id, sess.stderr_text())
        if st != "ok" or not init_resp or "error" in init_resp:
            err = (init_resp or {}).get("error") or sess.stderr_text().strip() or "ACP initialize failed"
            return {
                "ok": False,
                "config_error": f"ACP initialize failed on '{spec.id}': {err}",
                "parsed": _make_parsed(text_chunks, turns, tool_calls, usage_totals, stop_reason, session_id, t0),
                "stderr": sess.stderr_text(),
                "warnings": warnings,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }

        # 3. ACP Handshake: session/new
        new_deadline = min(deadline, time.monotonic() + 15.0)
        new_id = sess.send_request("session/new", {"cwd": cwd, "mcpServers": []})
        st, new_resp = _wait_for_response(new_id, new_deadline)
        if st == "cancelled":
            return _cancelled_result(t0, text_chunks, tool_calls, usage_totals, warnings, permission_denials, observed_model, session_id)
        if st == "timeout":
            return _timeout_result(t0, f"ACP session/new timed out ({spec.id})", text_chunks, tool_calls, usage_totals, warnings, permission_denials, observed_model, session_id, sess.stderr_text())
        if st != "ok" or not new_resp or "error" in new_resp:
            err = (new_resp or {}).get("error") or sess.stderr_text().strip() or "ACP session/new failed"
            return {
                "ok": False,
                "config_error": f"ACP session/new failed on '{spec.id}': {err}",
                "parsed": _make_parsed(text_chunks, turns, tool_calls, usage_totals, stop_reason, session_id, t0),
                "stderr": sess.stderr_text(),
                "warnings": warnings,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }

        new_result = new_resp.get("result") if isinstance(new_resp.get("result"), dict) else {}
        session_id = str(new_result.get("sessionId") or "").strip() or None
        if not session_id:
            return {
                "ok": False,
                "config_error": f"ACP agent '{spec.id}' returned no sessionId in session/new",
                "parsed": _make_parsed(text_chunks, turns, tool_calls, usage_totals, stop_reason, session_id, t0),
                "stderr": sess.stderr_text(),
                "warnings": warnings,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
        readback = extract_readback_model(new_result)
        if readback:
            observed_model = readback

        # 4. Programmatic model switch (`session/set_config_option` <-> `session/set_model`)
        if spec.model_control == "acp_set_model" and model:
            opt_id = _find_model_config_option_id(new_result)
            # Prefer set_config_option when server advertised a model configOption (ACP v1, e.g. opencode);
            # otherwise try session/set_model first and fall back on -32601 Method not found.
            methods_to_try: list[tuple[str, dict[str, Any]]] = (
                [
                    ("session/set_config_option", {"sessionId": session_id, "configId": opt_id, "value": model}),
                    ("session/set_model", {"sessionId": session_id, "modelId": model}),
                ]
                if opt_id
                else [
                    ("session/set_model", {"sessionId": session_id, "modelId": model}),
                    ("session/set_config_option", {"sessionId": session_id, "configId": "model", "value": model}),
                ]
            )
            set_err_msg: str | None = None
            for m_name, m_params in methods_to_try:
                set_deadline = min(deadline, time.monotonic() + 10.0)
                set_id = sess.send_request(m_name, m_params)
                st, set_resp = _wait_for_response(set_id, set_deadline)
                if st == "cancelled":
                    return _cancelled_result(t0, text_chunks, tool_calls, usage_totals, warnings, permission_denials, observed_model, session_id)
                if st == "timeout":
                    return _timeout_result(t0, f"ACP {m_name} timed out ({spec.id})", text_chunks, tool_calls, usage_totals, warnings, permission_denials, observed_model, session_id, sess.stderr_text())
                if st == "ok" and set_resp and "result" in set_resp:
                    rb2 = extract_readback_model(set_resp.get("result"))
                    if rb2:
                        observed_model = rb2
                    set_err_msg = None
                    break
                err_obj = (set_resp or {}).get("error") if isinstance(set_resp, dict) else None
                code = err_obj.get("code") if isinstance(err_obj, dict) else None
                set_err_msg = str(err_obj or f"{m_name} failed")
                if code == -32601:
                    continue
                break
            if set_err_msg is not None and not (observed_model and models_match(model, observed_model)):
                raise AcpPolicyError(
                    f"[ACP_MODEL_SWITCH_FAILED] ACP agent '{spec.id}' rejected model {model!r}: {set_err_msg}"
                )

        if spec.model_control == "none" and model:
            warnings.append(
                f"[ACP_MODEL_CONTROL_NONE] ACP agent '{spec.id}' has model_control='none'; "
                f"requested model {model!r} cannot be programmatically selected."
            )

        # 5. Strict Fail-Closed Read-Back Model Verification BEFORE Turn 1
        verified_model = verify_readback_model(
            requested_model=model,
            readback_model=observed_model,
            model_control=spec.model_control,
            allow_brain=allow_brain,
            is_forbidden_fn=is_forbidden_fn,
            user_config=user_config,
            stage="pre_turn",
        )

        # 6. Turn 1: session/prompt
        turns = 1
        combined = f"[SYSTEM INSTRUCTIONS]\n{sys_prompt}\n\n[TASK]\n{user_prompt}"
        prompt_id = sess.send_request(
            "session/prompt",
            {
                "sessionId": session_id,
                "prompt": [{"type": "text", "text": combined}],
            },
        )
        st, prompt_resp = _wait_for_response(prompt_id, deadline)
        if st == "cancelled":
            _send_cancel_and_harvest()
            return _cancelled_result(t0, text_chunks, tool_calls, usage_totals, warnings, permission_denials, verified_model, session_id)
        if st == "timeout":
            _send_cancel_and_harvest()
            return _timeout_result(t0, f"ACP prompt timed out after {timeout}s ({spec.id})", text_chunks, tool_calls, usage_totals, warnings, permission_denials, verified_model, session_id, sess.stderr_text())
        if st != "ok" or not prompt_resp:
            err_msg = f"ACP agent '{spec.id}' closed stdout before prompt completed"
            return {
                "ok": False,
                "error": err_msg,
                "parsed": _make_parsed(text_chunks, turns, tool_calls, usage_totals, stop_reason, session_id, t0, error=err_msg),
                "stderr": sess.stderr_text(),
                "warnings": warnings,
                "permission_denials": permission_denials,
                "verified_model": verified_model,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }
        if "error" in prompt_resp:
            err_obj = prompt_resp["error"]
            err_msg = f"ACP prompt error: {err_obj}"
            return {
                "ok": False,
                "error": err_msg,
                "parsed": _make_parsed(text_chunks, turns, tool_calls, usage_totals, stop_reason, session_id, t0, error=err_msg),
                "stderr": sess.stderr_text(),
                "warnings": warnings,
                "permission_denials": permission_denials,
                "verified_model": verified_model,
                "duration_ms": int((time.monotonic() - t0) * 1000),
            }

        p_res = prompt_resp.get("result") if isinstance(prompt_resp.get("result"), dict) else {}
        stop_reason = str(p_res.get("stopReason") or p_res.get("stop_reason") or "").strip() or None
        for k, v in _extract_usage_numbers(p_res).items():
            if k == "cost_usd":
                usage_totals[k] = max(float(usage_totals[k]), float(v))
            else:
                usage_totals[k] = max(int(usage_totals[k]), int(v))
        if isinstance(p_res.get("text"), str) and p_res["text"].strip() and not text_chunks:
            _emit_chunk(p_res["text"])

        # 7. Post-Turn-1 read-back model verification (catches server lying on session/new then reporting flagship in usage)
        post_model = extract_readback_model(p_res) or observed_model
        if post_model:
            verified_model = verify_readback_model(
                requested_model=model,
                readback_model=post_model,
                model_control=spec.model_control,
                allow_brain=allow_brain,
                is_forbidden_fn=is_forbidden_fn,
                user_config=user_config,
                stage="post_turn",
            )

        # Estimate cost from catalog if agent omitted USD cost
        if usage_totals["cost_usd"] <= 0 and (usage_totals["input_tokens"] > 0 or usage_totals["output_tokens"] > 0):
            model_entry = catalog.lookup_model(verified_model or model or "", user_config)
            pricing = model_entry.get("cost_per_1m") if isinstance(model_entry, dict) else None
            usage_totals["cost_usd"] = catalog.estimate_cost_usd(
                pricing,
                input_tokens=usage_totals["input_tokens"],
                output_tokens=usage_totals["output_tokens"],
                cache_read_tokens=usage_totals["cache_read_tokens"],
                cache_write_tokens=usage_totals["cache_write_tokens"],
            )

        parsed = _make_parsed(text_chunks, turns, tool_calls, usage_totals, stop_reason, session_id, t0)
        return {
            "ok": True,
            "parsed": parsed,
            "stdout": parsed["text"],
            "stderr": sess.stderr_text(),
            "warnings": warnings,
            "permission_denials": permission_denials,
            "verified_model": verified_model or model,
            "agent_id": spec.id,
            "model_control": spec.model_control,
            "duration_ms": int((time.monotonic() - t0) * 1000),
        }
    finally:
        sess.close(grace=0.5)


def _empty_parsed() -> dict[str, Any]:
    return {
        "text": "",
        "error": None,
        "turns": 0,
        "tool_calls": 0,
        "edit_write_calls": 0,
        "last_tool": None,
        "in_flight_tool": None,
        "input_tokens": 0,
        "output_tokens": 0,
        "cache_read_tokens": 0,
        "cache_write_tokens": 0,
        "cost_usd": 0.0,
        "stop_reason": None,
        "turn_durations_ms": [],
        "backend_session_id": None,
        "duration_ms": 0,
    }


def _make_parsed(
    chunks: list[str],
    turns: int,
    tool_calls: int,
    usage: dict[str, Any],
    stop_reason: str | None,
    session_id: str | None,
    t0: float,
    error: str | None = None,
) -> dict[str, Any]:
    dur = int((time.monotonic() - t0) * 1000)
    return {
        "text": "".join(chunks).strip(),
        "error": error,
        "turns": turns,
        "tool_calls": tool_calls,
        "edit_write_calls": 0,
        "last_tool": None,
        "in_flight_tool": None,
        "input_tokens": int(usage.get("input_tokens") or 0),
        "output_tokens": int(usage.get("output_tokens") or 0),
        "cache_read_tokens": int(usage.get("cache_read_tokens") or 0),
        "cache_write_tokens": int(usage.get("cache_write_tokens") or 0),
        "cost_usd": float(usage.get("cost_usd") or 0.0),
        "stop_reason": stop_reason,
        "turn_durations_ms": [dur] if turns else [],
        "backend_session_id": session_id,
        "duration_ms": dur,
    }


def _cancelled_result(
    t0: float,
    chunks: list[str],
    tool_calls: int,
    usage: dict[str, Any],
    warnings: list[str],
    denials: list[str],
    verified_model: str | None,
    session_id: str | None,
) -> dict[str, Any]:
    parsed = _make_parsed(chunks, 1, tool_calls, usage, "cancelled", session_id, t0)
    return {
        "ok": False,
        "cancelled": True,
        "parsed": parsed,
        "stdout": parsed["text"],
        "stderr": "",
        "warnings": warnings,
        "permission_denials": denials,
        "verified_model": verified_model,
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


def _timeout_result(
    t0: float,
    err_msg: str,
    chunks: list[str],
    tool_calls: int,
    usage: dict[str, Any],
    warnings: list[str],
    denials: list[str],
    verified_model: str | None,
    session_id: str | None,
    stderr: str,
) -> dict[str, Any]:
    parsed = _make_parsed(chunks, 1, tool_calls, usage, "timeout", session_id, t0)
    return {
        "ok": False,
        "timed_out": True,
        "error": err_msg,
        "parsed": parsed,
        "stdout": parsed["text"],
        "stderr": stderr,
        "warnings": warnings,
        "permission_denials": denials,
        "verified_model": verified_model,
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }

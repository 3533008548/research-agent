"""
⚙️ 统一配置 — 合并 .env + config.yaml + CLI 参数

优先级: CLI > 环境变量 > runtime/settings.json > config.yaml > 默认值

用法:
  cfg = Config.load()
  cfg.model          → "deepseek-flash"
  cfg.deepseek_key   → "sk-xxx"
  cfg.pdf_max_pages  → 15
"""

import os
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

from infra.runtime_paths import RuntimePaths

_PATH_FIELDS = ("checkpoint_db", "memory_db", "daily_db", "chroma_dir", "papers_dir", "images_dir", "profile_path")


def _mcp_servers(servers, timeout):
    if not isinstance(servers, list):
        return
    for entry in servers:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("name") or "").strip()
        command = str(entry.get("command") or "").strip()
        if not name or not command:
            continue
        args, env, allowed = entry.get("args"), entry.get("env"), entry.get("allowed_tools")
        yield {
            "name": name, "command": command,
            "args": list(map(str, args)) if isinstance(args, list) else [],
            "env": {str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {},
            "cwd": str(entry.get("cwd") or ""),
            "timeout_seconds": float(entry.get("timeout_seconds", timeout)),
            "enabled": bool(entry.get("enabled", True)),
            "allowed_tools": frozenset(map(str, allowed)) if isinstance(allowed, list) else frozenset(),
        }


@dataclass
class Config:
    model: str = "deepseek-flash"
    vision_model: str = "deepseek-flash"
    deepseek_key: str = ""
    api_url: str = "https://api.deepseek.com/chat/completions"
    hf_endpoint: str = ""
    openalex_api_key: str = ""
    ieee_api_key: str = ""

    pdf_max_pages: int = 15
    rag_enabled: bool = True
    rag_embedding_model: str = "all-MiniLM-L6-v2"
    rag_embedding_dimensions: int = 384
    rag_embedding_max_length: int = 256
    rag_embedding_batch_size: int = 32
    rag_embedding_device: str = "cpu"
    rag_embedding_collection: str = "papers"
    rag_reranker_enabled: bool = False
    rag_reranker_model: str = "cross-encoder/mmarco-mMiniLMv2-L12-H384-v1"
    rag_reranker_candidate_limit: int = 20
    rag_reranker_max_length: int = 512

    ui_port: int = 7860
    ui_debug: bool = False
    daily_search_enabled: bool = False
    verify_timeout_seconds: int = 120
    daily_request_timeout_seconds: int = 8
    daily_keyword_concurrency: int = 2
    daily_max_results_per_keyword: int = 3
    daily_sources: tuple[str, ...] = ("openalex", "openaire", "dblp")
    api_max_concurrency: int = 4
    api_interactive_reserved_slots: int = 1
    api_queue_size: int = 20
    api_connect_timeout_seconds: float = 3.05
    api_read_timeout_seconds: int = 30
    api_request_deadline_seconds: int = 180
    api_max_retries: int = 2
    api_circuit_failure_threshold: int = 3
    api_circuit_recovery_seconds: int = 120

    # External MCP servers to consume.  Empty means the feature is off, which
    # is the default: reaching out to another process is an operator's
    # decision, not something the agent does on its own.
    mcp_servers: tuple[dict[str, Any], ...] = ()
    mcp_enabled: bool = False
    mcp_tool_timeout_seconds: float = 30.0
    mcp_circuit_failure_threshold: int = 3
    mcp_circuit_recovery_seconds: int = 120

    data_dir: str = "runtime"
    checkpoint_db: str = ""
    memory_db: str = ""
    daily_db: str = ""
    chroma_dir: str = ""
    papers_dir: str = ""
    images_dir: str = ""
    profile_path: str = ""
    runtime_paths: RuntimePaths = field(init=False, repr=False)

    def __post_init__(self) -> None:
        paths = RuntimePaths.from_root(self.data_dir)
        paths.ensure_initialized()
        self.runtime_paths = paths
        self.data_dir = str(paths.root)
        # 工具模块无需持有 Config；同步到进程环境确保它们使用同一数据根目录。
        os.environ["APP_DATA_DIR"] = self.data_dir
        for key in _PATH_FIELDS:
            if not getattr(self, key):
                setattr(self, key, str(getattr(paths, key)))

    @classmethod
    def load(cls, cli_overrides: dict | None = None) -> "Config":
        """加载配置：.env → config.yaml → CLI overrides"""
        # ── 1. 基础默认 ──
        cfg = {f.name: f.default for f in fields(cls) if f.init and f.name not in _PATH_FIELDS}

        # ── 2. .env 加载（API Key 等） ──
        try:
            from dotenv import load_dotenv as _load_dotenv
            for p in [".env", str(Path.home() / ".env")]:
                if os.path.exists(p):
                    _load_dotenv(p)
                    break
            _load_dotenv()
        except ImportError:
            pass

        # ── 3. config.yaml 加载 ──
        config_path = Path("config.yaml")
        try:
            import yaml
        except ImportError as exc:
            if config_path.exists():
                raise RuntimeError(
                    "检测到 config.yaml，但缺少 PyYAML；请安装 requirements.txt"
                ) from exc
            yaml = None
        if yaml is not None and config_path.exists():
            try:
                with config_path.open(encoding="utf-8") as f:
                    yaml_cfg = yaml.safe_load(f) or {}
                if not isinstance(yaml_cfg, dict):
                    raise ValueError("config.yaml 的顶层必须是键值对象")

                def apply(section, prefix, names):
                    for name in names:
                        key = prefix + name
                        cfg[key] = section.get(name, cfg[key])

                apply(yaml_cfg, "", ("model", "vision_model"))
                apply(yaml_cfg.get("pdf", {}), "pdf_", ("max_pages",))
                rag = yaml_cfg.get("rag", {})
                apply(rag, "rag_", ("enabled",))
                for section, names in (
                    ("embedding", ("model", "dimensions", "max_length", "batch_size", "device", "collection")),
                    ("reranker", ("enabled", "model", "candidate_limit", "max_length")),
                ):
                    if isinstance(rag.get(section), dict):
                        apply(rag[section], f"rag_{section}_", names)

                apply(yaml_cfg.get("ui", {}), "ui_", ("port",))
                daily = yaml_cfg.get("daily_search", {})
                cfg["daily_search_enabled"] = daily.get("enabled", False)
                apply(daily, "daily_", ("request_timeout_seconds", "keyword_concurrency", "max_results_per_keyword"))
                if isinstance(daily.get("sources"), list):
                    sources = (str(source).strip().lower() for source in daily["sources"])
                    cfg["daily_sources"] = tuple(s for s in sources if s in cls.daily_sources) or cls.daily_sources

                apply(yaml_cfg.get("agent", {}), "", ("verify_timeout_seconds",))
                mcp = yaml_cfg.get("mcp", {})
                apply(mcp, "mcp_", ("enabled", "tool_timeout_seconds", "circuit_failure_threshold", "circuit_recovery_seconds"))
                cfg["mcp_enabled"] = bool(cfg["mcp_enabled"])
                cfg["mcp_tool_timeout_seconds"] = float(cfg["mcp_tool_timeout_seconds"])
                cfg["mcp_circuit_failure_threshold"] = max(1, int(cfg["mcp_circuit_failure_threshold"]))
                cfg["mcp_circuit_recovery_seconds"] = max(10, int(cfg["mcp_circuit_recovery_seconds"]))
                cfg["mcp_servers"] = tuple(_mcp_servers(mcp.get("servers"), cfg["mcp_tool_timeout_seconds"]))

                settings = yaml_cfg.get("api_resilience", {})
                for key in (
                    "max_concurrency", "interactive_reserved_slots", "queue_size", "connect_timeout_seconds",
                    "read_timeout_seconds", "request_deadline_seconds", "max_retries",
                    "circuit_failure_threshold", "circuit_recovery_seconds",
                ):
                    if key in settings:
                        cfg[f"api_{key}"] = settings[key]
            except (OSError, ValueError, yaml.YAMLError, TypeError, AttributeError) as exc:
                raise ValueError(f"无法读取 config.yaml：{exc}") from exc

        # ── 4. 运行时用户设置（UI 修改写入这里，不污染源码配置） ──
        cli_data_dir = (cli_overrides or {}).get("data_dir")
        data_dir = cli_data_dir or os.getenv("APP_DATA_DIR") or "runtime"
        paths = RuntimePaths.from_root(data_dir)
        paths.ensure_initialized()
        user_settings = paths.read_settings()
        validators = {
            "model": lambda value: isinstance(value, str) and bool(value.strip()),
            "vision_model": lambda value: isinstance(value, str) and bool(value.strip()),
            "rag_enabled": lambda value: isinstance(value, bool),
            "pdf_max_pages": lambda value: isinstance(value, int) and not isinstance(value, bool),
            "daily_search_enabled": lambda value: isinstance(value, bool),
        }
        for key, valid in validators.items():
            if key in user_settings and valid(user_settings[key]):
                cfg[key] = user_settings[key]

        # ── 5. 环境变量覆盖 ──
        env_map = {
            "DEEPSEEK_API_KEY": "deepseek_key",
            "DEEPSEEK_API_URL": "api_url",
            "HF_ENDPOINT": "hf_endpoint",
            "OPENALEX_API_KEY": "openalex_api_key",
            "IEEE_API_KEY": "ieee_api_key",
            "DEEPSEEK_MODEL": "model",
            "DEEPSEEK_VISION_MODEL": "vision_model",
        }
        for env, attr in env_map.items():
            val = os.getenv(env, "")
            if val:
                cfg[attr] = val

        # ── 6. CLI 覆盖 ──
        cfg.update({k: v for k, v in (cli_overrides or {}).items() if k in cfg and v is not None})
        cfg["data_dir"] = str(paths.root)
        for env, key in env_map.items():
            if key.endswith("_key") and not cfg[key]:
                cfg[key] = os.getenv(env, "")

        for key in ("rag_embedding_model", "rag_reranker_model", "rag_embedding_collection", "rag_embedding_device"):
            cfg[key] = str(cfg[key] or getattr(cls, key))
        cfg["rag_embedding_device"] = cfg["rag_embedding_device"].strip().lower()
        cfg["rag_embedding_collection"] = cfg["rag_embedding_collection"].strip()
        cfg["rag_embedding_dimensions"] = max(0, int(cfg["rag_embedding_dimensions"] or 0))
        cfg["rag_embedding_max_length"] = max(64, int(cfg["rag_embedding_max_length"] or cls.rag_embedding_max_length))
        cfg["rag_embedding_batch_size"] = max(1, min(256, int(cfg["rag_embedding_batch_size"] or cls.rag_embedding_batch_size)))
        cfg["rag_reranker_enabled"] = bool(cfg["rag_reranker_enabled"])
        cfg["rag_reranker_candidate_limit"] = max(1, min(20, int(cfg["rag_reranker_candidate_limit"])))
        cfg["rag_reranker_max_length"] = max(64, int(cfg["rag_reranker_max_length"] or cls.rag_reranker_max_length))
        cfg["daily_sources"] = tuple(cfg["daily_sources"])
        cfg["daily_keyword_concurrency"] = max(1, min(2, int(cfg["daily_keyword_concurrency"])))
        cfg["daily_max_results_per_keyword"] = max(1, min(5, int(cfg["daily_max_results_per_keyword"])))
        cfg["mcp_enabled"] = bool(cfg["mcp_enabled"])
        cfg["mcp_servers"] = tuple(cfg["mcp_servers"] or ())
        for key in ("api_connect_timeout_seconds", "mcp_tool_timeout_seconds"):
            cfg[key] = max(1.0, float(cfg[key]))
        for key, minimum in {
            "verify_timeout_seconds": 3, "daily_request_timeout_seconds": 3,
            "api_max_concurrency": 1, "api_interactive_reserved_slots": 0, "api_queue_size": 0,
            "api_read_timeout_seconds": 3, "api_request_deadline_seconds": 5, "api_max_retries": 0,
            "api_circuit_failure_threshold": 1, "api_circuit_recovery_seconds": 10,
            "mcp_circuit_failure_threshold": 1, "mcp_circuit_recovery_seconds": 10,
        }.items():
            cfg[key] = max(minimum, int(cfg[key]))
        return cls(**cfg)


def paper_store_options(cfg: Config) -> dict[str, Any]:
    """Keep interactive, MCP and evaluation retrieval on the same collection and ranking budget."""
    return dict(
        persist_dir=cfg.chroma_dir, collection_name=cfg.rag_embedding_collection,
        embedding_model=cfg.rag_embedding_model, embedding_dimensions=cfg.rag_embedding_dimensions,
        embedding_max_length=cfg.rag_embedding_max_length, embedding_batch_size=cfg.rag_embedding_batch_size,
        embedding_device=cfg.rag_embedding_device, reranker_enabled=cfg.rag_reranker_enabled,
        reranker_model=cfg.rag_reranker_model, reranker_candidate_limit=cfg.rag_reranker_candidate_limit,
        reranker_max_length=cfg.rag_reranker_max_length,
    )

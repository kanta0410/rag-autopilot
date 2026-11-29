"""YAML config. This build always runs on CPU."""
from __future__ import annotations

import os
from dataclasses import dataclass, field, replace
from pathlib import Path

import yaml

REFUSAL = "資料からは判断できません。"


@dataclass
class Config:
    device: str = "cpu"
    cpu_threads: int = 4
    low_memory: bool = True
    max_file_mb: int = 8
    chunk_mode: str = "heading"
    max_chars: int = 480
    overlap_chars: int = 60
    batch_size: int = 4
    max_length: int = 256
    embedder_backend: str = "onnx"
    embedder_model: str = "intfloat/multilingual-e5-small"
    embedder_file: str = "onnx/model.onnx"
    tokenizer_file: str = "onnx/tokenizer.json"
    query_prefix: str = "query: "
    passage_prefix: str = "passage: "
    k: int = 5
    pool: int = 20
    rrf_k: int = 60
    bm25: bool = True
    dense: bool = True
    rerank: str = "lexical"
    query_rewrite: bool = True
    reader: str = "extractive"
    generative: bool = False
    refusal: str = REFUSAL
    aliases: dict = field(default_factory=dict)
    model_cache: str = ""
    warnings: list = field(default_factory=list)

    def replaced(self, **kwargs) -> "Config":
        return replace(self, **kwargs)


def _dig(data: dict, *keys, default=None):
    cur = data
    for key in keys:
        if not isinstance(cur, dict) or key not in cur:
            return default
        cur = cur[key]
    return cur


def load_config(path: str | Path | None = None) -> Config:
    raw = {}
    if path:
        text = Path(path).read_text(encoding="utf-8")
        raw = yaml.safe_load(text) or {}
        if not isinstance(raw, dict):
            raise ValueError("設定ファイルはマップである必要があります")
    warnings = []
    requested = str(raw.get("device", "cpu")).lower()
    if requested != "cpu":
        warnings.append(f"device={requested} は使わない。この版は CPU に固定する。")
    chunk = raw.get("chunk") or {}
    index = raw.get("index") or {}
    emb = raw.get("embedder") or {}
    ret = raw.get("retrieve") or {}
    aliases = raw.get("aliases") or {}
    if not isinstance(aliases, dict):
        raise ValueError("aliases はマップである必要があります")
    cfg = Config(
        device="cpu",
        cpu_threads=max(1, int(raw.get("cpu_threads", 4))),
        low_memory=bool(raw.get("low_memory", True)),
        max_file_mb=max(1, int(raw.get("max_file_mb", 8))),
        chunk_mode=str(chunk.get("mode", "heading")),
        max_chars=max(80, int(chunk.get("max_chars", 480))),
        overlap_chars=max(0, int(chunk.get("overlap_chars", 60))),
        batch_size=max(1, int(index.get("batch_size", 4))),
        max_length=max(32, int(index.get("max_length", 256))),
        embedder_backend=str(emb.get("backend", "onnx")),
        embedder_model=str(emb.get("model", "intfloat/multilingual-e5-small")),
        embedder_file=str(emb.get("file", "onnx/model.onnx")),
        tokenizer_file=str(emb.get("tokenizer", "onnx/tokenizer.json")),
        query_prefix=str(emb.get("query_prefix", "query: ")),
        passage_prefix=str(emb.get("passage_prefix", "passage: ")),
        k=max(1, int(ret.get("k", 5))),
        pool=max(1, int(ret.get("pool", 20))),
        rrf_k=max(1, int(ret.get("rrf_k", 60))),
        bm25=bool(ret.get("bm25", True)),
        dense=bool(ret.get("dense", True)),
        rerank=str(ret.get("rerank", "lexical")),
        query_rewrite=bool(ret.get("query_rewrite", True)),
        reader=str(raw.get("reader", "extractive")),
        generative=bool(raw.get("generative", False)),
        refusal=str(raw.get("refusal", REFUSAL)),
        aliases={str(k): str(v) for k, v in aliases.items()},
        model_cache=str(raw.get("model_cache", "")),
        warnings=warnings,
    )
    if cfg.chunk_mode not in ("heading", "fixed"):
        raise ValueError("chunk.mode は heading または fixed")
    if cfg.embedder_backend not in ("onnx", "hash"):
        raise ValueError("embedder.backend は onnx または hash")
    if cfg.rerank not in ("lexical", "off"):
        raise ValueError("retrieve.rerank は lexical または off")
    if cfg.reader not in ("extractive", "generative"):
        raise ValueError("reader は extractive または generative")
    if not cfg.bm25 and not cfg.dense:
        raise ValueError("bm25 と dense の両方を切ることはできません")
    return cfg


def assert_runtime(cfg: Config) -> None:
    if cfg.generative or cfg.reader == "generative":
        raise RuntimeError(
            "生成モデルはこの構成に入っていません。空きディスクが約 11GB の CPU 機向けに、"
            "答えは抜粋（extractive）だけです。reader: extractive かつ generative: false にしてください。"
        )


def default_model_cache(cfg: Config) -> Path:
    if cfg.model_cache:
        return Path(cfg.model_cache)
    env = os.environ.get("AUTORAG2_CACHE")
    if env:
        return Path(env)
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA")
        if base:
            return Path(base) / "autorag2" / "models"
        return Path.cwd() / ".autorag2-models"
    xdg = os.environ.get("XDG_CACHE_HOME")
    if xdg:
        return Path(xdg) / "autorag2" / "models"
    return Path.home() / ".cache" / "autorag2"


def apply_threads(n: int) -> None:
    value = str(max(1, int(n)))
    for key in ("OMP_NUM_THREADS", "MKL_NUM_THREADS", "OPENBLAS_NUM_THREADS", "NUMEXPR_NUM_THREADS"):
        os.environ.setdefault(key, value)
    os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

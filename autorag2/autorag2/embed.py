"""Embedders. Default is ONNX on CPU. Hash is for tests and wiring checks."""
from __future__ import annotations

import hashlib

import numpy as np

from .config import Config, apply_threads, default_model_cache


class HashEmbedder:
    """Trigram hashing. Overlap only, not meaning. Tests use this."""

    name = "hash-trigram"
    dim = 256

    def __init__(self, cfg: Config | None = None):
        self.cfg = cfg

    def _vec(self, text: str) -> np.ndarray:
        values = np.zeros(self.dim, dtype=np.float32)
        compact = "".join((text or "").split())
        if not compact:
            return values
        span = compact if len(compact) >= 3 else compact + "  "
        for i in range(len(span) - 2):
            gram = span[i:i + 3]
            digest = hashlib.blake2b(gram.encode("utf-8"), digest_size=4).digest()
            number = int.from_bytes(digest, "little")
            values[number % self.dim] += 1.0 if (number >> 31) & 1 else -1.0
        norm = float(np.linalg.norm(values))
        if norm:
            values /= norm
        return values

    def encode_docs(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        return np.stack([self._vec(text) for text in texts])

    def encode_query(self, text: str) -> np.ndarray:
        return self._vec(text)


class OnnxEmbedder:
    """CPU ONNX sentence embedding. CUDA providers are never requested."""

    def __init__(self, cfg: Config):
        apply_threads(cfg.cpu_threads)
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer

        cache = default_model_cache(cfg)
        cache.mkdir(parents=True, exist_ok=True)
        model_path = hf_hub_download(
            repo_id=cfg.embedder_model,
            filename=cfg.embedder_file,
            cache_dir=str(cache),
            token=False,
        )
        tok_path = hf_hub_download(
            repo_id=cfg.embedder_model,
            filename=cfg.tokenizer_file,
            cache_dir=str(cache),
            token=False,
        )
        self.cfg = cfg
        self.name = cfg.embedder_model
        self.tok = Tokenizer.from_file(tok_path)
        self.tok.enable_truncation(max_length=cfg.max_length)
        pad_id = self.tok.token_to_id("[PAD]")
        if pad_id is None:
            pad_id = self.tok.token_to_id("<pad>")
        if pad_id is None:
            pad_id = 0
        self.tok.enable_padding(pad_id=int(pad_id), pad_token="[PAD]")
        options = ort.SessionOptions()
        options.intra_op_num_threads = cfg.cpu_threads
        options.inter_op_num_threads = 1
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_EXTENDED
        if cfg.low_memory:
            options.enable_cpu_mem_arena = False
            options.enable_mem_pattern = False
        self.session = ort.InferenceSession(
            model_path,
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self.input_names = [item.name for item in self.session.get_inputs()]
        self._probe = self.encode_docs(["probe"])
        self.dim = int(self._probe.shape[1])

    def _run(self, texts: list[str]) -> np.ndarray:
        encoded = self.tok.encode_batch(texts)
        input_ids = np.array([item.ids for item in encoded], dtype=np.int64)
        attention = np.array([item.attention_mask for item in encoded], dtype=np.int64)
        feeds = {}
        for name in self.input_names:
            lowered = name.lower()
            if "input_id" in lowered:
                feeds[name] = input_ids
            elif "mask" in lowered:
                feeds[name] = attention
            elif "type" in lowered:
                feeds[name] = np.zeros_like(input_ids)
            else:
                raise RuntimeError(f"未知の ONNX 入力: {name}")
        outputs = self.session.run(None, feeds)
        matrix = None
        for output in outputs:
            if getattr(output, "ndim", 0) == 2:
                matrix = output
                break
        if matrix is None:
            hidden = next(output for output in outputs if getattr(output, "ndim", 0) == 3)
            mask = attention.astype(np.float32)[:, :, None]
            matrix = (hidden.astype(np.float32) * mask).sum(axis=1) / np.clip(mask.sum(axis=1), 1e-6, None)
        vectors = np.asarray(matrix, dtype=np.float32)
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.clip(norms, 1e-8, None)

    def encode_docs(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, getattr(self, "dim", 0) or 1), dtype=np.float32)
        prefix = self.cfg.passage_prefix
        batches = []
        size = self.cfg.batch_size
        for start in range(0, len(texts), size):
            chunk = [prefix + text for text in texts[start:start + size]]
            batches.append(self._run(chunk))
        return np.concatenate(batches, axis=0)

    def encode_query(self, text: str) -> np.ndarray:
        return self._run([self.cfg.query_prefix + (text or "")])[0]


def cpu_providers() -> list[str]:
    return ["CPUExecutionProvider"]


def load_embedder(cfg: Config):
    apply_threads(cfg.cpu_threads)
    if cfg.embedder_backend == "hash":
        return HashEmbedder(cfg)
    if cfg.embedder_backend == "onnx":
        return OnnxEmbedder(cfg)
    raise ValueError(cfg.embedder_backend)

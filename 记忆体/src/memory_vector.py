#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""向量检索子模块：bge-small-zh（ONNX，CPU）+ 语义相似度

- 只在需要时加载（懒加载），约 1–2 秒
- 向量缓存 ~/.dsh/cache/memory-vec.npz，按块文本哈希校验，记忆改了自动重建
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np

MODEL_DIR = Path(r"E:\DSH_tools\models\bge-base-zh")
ONNX = MODEL_DIR / "model_quantized.onnx"
TOK = MODEL_DIR / "tokenizer.json"
CACHE = Path.home() / ".dsh" / "cache" / f"memory-vec-{MODEL_DIR.name}.npz"
MAX_LEN = 512

_sess = None
_tok = None


def available() -> bool:
    return ONNX.exists() and TOK.exists()


def _load():
    global _sess, _tok
    if _sess is not None:
        return
    import onnxruntime as ort
    from tokenizers import Tokenizer
    so = ort.SessionOptions()
    so.intra_op_num_threads = 4
    so.log_severity_level = 3
    _sess = ort.InferenceSession(str(ONNX), so, providers=["CPUExecutionProvider"])
    _tok = Tokenizer.from_file(str(TOK))
    _tok.enable_truncation(max_length=MAX_LEN)
    _tok.enable_padding(length=None)


def embed(texts: list[str], batch: int = 16) -> np.ndarray:
    """返回 L2 归一化后的句向量（CLS pooling，bge 系列标准做法）"""
    _load()
    assert _sess is not None and _tok is not None
    names = {i.name for i in _sess.get_inputs()}
    out: list[np.ndarray] = []
    for i in range(0, len(texts), batch):
        chunk = [t if t.strip() else "空" for t in texts[i:i + batch]]
        encs = _tok.encode_batch(chunk)
        ids = np.array([e.ids for e in encs], dtype=np.int64)
        mask = np.array([e.attention_mask for e in encs], dtype=np.int64)
        feed = {"input_ids": ids, "attention_mask": mask}
        if "token_type_ids" in names:
            feed["token_type_ids"] = np.zeros_like(ids)
        hidden = _sess.run(None, feed)[0]          # (B, T, H)
        cls = hidden[:, 0, :]
        norm = np.linalg.norm(cls, axis=1, keepdims=True)
        norm[norm == 0] = 1.0
        out.append(cls / norm)
    return np.vstack(out)


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8", "replace")).hexdigest()[:16]


def build(chunks: list[dict]) -> np.ndarray:
    """给每个块算向量并缓存"""
    keys = [_hash((c.get("ctx") or "") + "\n" + c["text"]) for c in chunks]
    if CACHE.exists():
        try:
            z = np.load(CACHE, allow_pickle=False)
            if list(z["keys"]) == keys:
                return z["vec"]
        except Exception:
            pass
    texts = [((c.get("ctx") or "") + " " + c["text"])[:1200] for c in chunks]
    vec = embed(texts)
    CACHE.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(CACHE, vec=vec, keys=np.array(keys))
    return vec


def sims(query: str, chunks: list[dict]) -> np.ndarray:
    vec = build(chunks)
    q = embed([query])
    return (vec @ q[0]).astype(np.float32)

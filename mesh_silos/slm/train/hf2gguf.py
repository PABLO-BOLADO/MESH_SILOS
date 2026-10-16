"""Convert a HuggingFace LlamaForCausalLM model to GGUF, in-process.

We only support the Llama-family architecture (Llama / Mistral /
EuroLLM / OpenEuroLLM all share it). No external ``convert_hf_to_gguf.py``
needed — everything goes through the ``gguf`` Python package.

What it does:

1. Loads ``config.json`` to read the model hyperparameters (n_layers,
   n_heads, n_embd, …) and writes them as GGUF metadata.
2. Loads ``tokenizer.model`` (SentencePiece) to write the vocabulary.
3. Walks the safetensors shards and maps HF tensor names to GGUF
   tensor names (``model.layers.{i}.self_attn.q_proj.weight`` →
   ``blk.{i}.attn_q.weight``, etc.).
4. Writes F16 GGUF (no quantization) — quantization is a separate step.

The output GGUF can then be quantized in-process by
:func:`mesh_silos.slm.train.merge.quantize_gguf`.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

#: Shown when the optional ``gguf`` package is missing. A module constant
#: so a test can assert the exact instructions the user is shown.
#: ASCII only: this string reaches a Windows console through cp1252,
#: which cannot encode a right-arrow and would raise instead of printing.
GGUF_INSTALL_HINT = (
    "HF-to-GGUF conversion needs the gguf package (pure Python, no system "
    "binaries). Install it offline, e.g. from a local wheelhouse: "
    "pip install 'silos[train]'"
)


def _load_gguf_writer():
    """Import ``GGUFWriter`` lazily, or explain how to install it.

    v0.8.6: this used to be a module-scope ``from gguf import
    GGUFWriter``, which meant ``import mesh_silos.slm.train.hf2gguf`` raised
    ``ModuleNotFoundError`` on any machine without the ``train`` extra —
    the only unguarded optional import left in the package. Every other
    optional dependency loads this way, so a missing backend degrades to
    an explanation rather than breaking the import.
    """
    try:
        from gguf import GGUFWriter
    except ImportError as exc:  # pragma: no cover - depends on env
        raise ModuleNotFoundError(GGUF_INSTALL_HINT, name="gguf") from exc
    return GGUFWriter


# HF name → GGUF name mapping for the Llama family.
# Embeddings and output stay as 1-D token / output.
HF_TO_GGUF: dict[str, str] = {
    "model.embed_tokens.weight": "token_embd.weight",
    "model.norm.weight": "output_norm.weight",
    "lm_head.weight": "output.weight",
    "model.layers.{i}.input_layernorm.weight": "blk.{i}.attn_norm.weight",
    "model.layers.{i}.post_attention_layernorm.weight": "blk.{i}.ffn_norm.weight",
    "model.layers.{i}.self_attn.q_proj.weight": "blk.{i}.attn_q.weight",
    "model.layers.{i}.self_attn.k_proj.weight": "blk.{i}.attn_k.weight",
    "model.layers.{i}.self_attn.v_proj.weight": "blk.{i}.attn_v.weight",
    "model.layers.{i}.self_attn.o_proj.weight": "blk.{i}.attn_output.weight",
    "model.layers.{i}.mlp.gate_proj.weight": "blk.{i}.ffn_gate.weight",
    "model.layers.{i}.mlp.up_proj.weight": "blk.{i}.ffn_up.weight",
    "model.layers.{i}.mlp.down_proj.weight": "blk.{i}.ffn_down.weight",
}

#: HF tensor names that are **not** written to the GGUF, whatever the table above
#: might suggest. ``rotary_emb.inv_freq`` was listed as a mapping with the
#: comment "optional, ignored", and ``_map_tensor_name``'s docstring said it
#: "returns None if the tensor should be skipped (e.g. rotary inv_freq — derived
#: at inference time)" — but the table mapping wins in the code, so the tensor
#: was written to the file under ``blk.{i}.rope_inv_freq``. Two comments said
#: one thing and the code did another; the code now does what both comments say.
#: Skipping is also the safer direction: the value is recomputed from
#: ``rope_theta``/``context_length`` at load time, so omitting it cannot break a
#: file, while an unexpected tensor in a GGUF produces load-time warnings.
NOT_WRITTEN: tuple[str, ...] = (
    "rotary_emb.inv_freq",
    "rotary_emb.cos_cached",
    "rotary_emb.sin_cached",
)


def _map_tensor_name(hf_name: str, n_layers: int) -> str | None:
    """Map a HF tensor name to its GGUF equivalent.

    Returns ``None`` when the tensor must not be written: a rotation cache that
    is derived at inference (:data:`NOT_WRITTEN`), a layer index outside the
    model, or a name the table does not know.
    """
    if hf_name.endswith(NOT_WRITTEN) or any(part in hf_name for part in NOT_WRITTEN):
        return None
    if hf_name in HF_TO_GGUF:
        return HF_TO_GGUF[hf_name]
    if ".layers." in hf_name:
        prefix, rest = hf_name.split(".layers.", 1)
        idx, _, tail = rest.partition(".")
        try:
            i = int(idx)
        except ValueError:
            return None
        if not (0 <= i < n_layers):
            return None
        key = f"{prefix}.layers.{{i}}.{tail}"
        if key in HF_TO_GGUF:
            return HF_TO_GGUF[key].format(i=i)
    return None


def _iter_safetensors(model_dir: Path):
    """Yield ``(key, tensor)`` for every tensor in the model dir."""
    # Single-file safetensors.
    single = model_dir / "model.safetensors"
    if single.exists():
        from safetensors import safe_open

        with safe_open(str(single), framework="pt") as f:
            for k in f.keys():
                yield k, f.get_tensor(k)
        return
    # Sharded safetensors.
    index = model_dir / "model.safetensors.index.json"
    if index.exists():
        from safetensors import safe_open

        with index.open(encoding="utf-8") as fh:
            shards = json.load(fh).get("weight_map", {})
        opened: dict[str, object] = {}
        for k, shard in shards.items():
            if shard not in opened:
                opened[shard] = safe_open(str(model_dir / shard), framework="pt")
            yield k, opened[shard].get_tensor(k)
        return
    raise FileNotFoundError(f"No safetensors found in {model_dir}")


def convert_hf_to_gguf(model_dir: str | Path, out_path: str | Path, *, arch: str = "llama") -> Path:
    """Convert a HF Llama-family model to a GGUF file.

    Args:
        model_dir: directory containing config.json + tokenizer.model
            + model*.safetensors.
        out_path: path to write the resulting GGUF.
        arch: GGUF architecture name (``"llama"`` is the default and
            covers Llama, Mistral, EuroLLM and OpenEuroLLM).

    Returns:
        The on-disk path of the GGUF file.
    """
    model_dir = Path(model_dir)
    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    cfg = json.loads((model_dir / "config.json").read_text(encoding="utf-8"))
    n_layers = cfg["num_hidden_layers"]
    n_heads = cfg["num_attention_heads"]
    n_kv = cfg.get("num_key_value_heads", n_heads)
    n_embd = cfg["hidden_size"]
    intermediate = cfg["intermediate_size"]
    ctx_len = cfg.get("max_position_embeddings", 4096)
    rope_theta = cfg.get("rope_theta", 10000.0)
    rms_eps = cfg.get("rms_norm_eps", 1e-6)
    vocab_size = cfg.get("vocab_size", 32000)

    writer = _load_gguf_writer()(str(out_path), arch)

    # Required metadata.
    writer.add_context_length(ctx_len)
    writer.add_embedding_length(n_embd)
    writer.add_block_count(n_layers)
    writer.add_feed_forward_length(intermediate)
    writer.add_head_count(n_heads)
    writer.add_head_count_kv(n_kv)
    writer.add_rope_freq_base(rope_theta)
    writer.add_layer_norm_rms_eps(rms_eps)

    writer.add_uint32(f"{arch}.context_length", ctx_len)
    writer.add_uint32(f"{arch}.embedding_length", n_embd)
    writer.add_uint32(f"{arch}.block_count", n_layers)
    writer.add_uint32(f"{arch}.feed_forward_length", intermediate)
    writer.add_uint32(f"{arch}.attention.head_count", n_heads)
    writer.add_uint32(f"{arch}.attention.head_count_kv", n_kv)
    writer.add_float32(f"{arch}.rope.freq_base", rope_theta)
    writer.add_float32(f"{arch}.attention.layer_norm_rms_epsilon", rms_eps)

    # Vocabulary: read SentencePiece tokenizer.model if present.
    tok_path = model_dir / "tokenizer.model"
    if tok_path.exists():
        from sentencepiece import SentencePieceProcessor

        sp = SentencePieceProcessor()
        sp.Load(str(tok_path))
        vocab_size_actual = sp.GetPieceSize()
        tokens: list[str] = []
        scores: list[float] = []
        for i in range(vocab_size_actual):
            tokens.append(sp.IdToPiece(i))
            scores.append(sp.GetScore(i))
        writer.add_tokenizer_model("llama")
        writer.add_token_list(tokens)
        writer.add_token_scores(scores)
    else:
        # Fall back: write a placeholder of the configured vocab size.
        writer.add_tokenizer_model("llama")
        writer.add_token_list([f"<tok{i}>" for i in range(vocab_size)])

    # Tensors.
    written = 0
    skipped = 0
    for hf_name, tensor in _iter_safetensors(model_dir):
        gguf_name = _map_tensor_name(hf_name, n_layers)
        if gguf_name is None:
            skipped += 1
            continue
        # GGUF expects numpy; convert torch tensors.
        try:
            arr = tensor.numpy() if hasattr(tensor, "numpy") else tensor
        except Exception:
            arr = tensor
        writer.add_tensor(gguf_name, arr)
        written += 1

    writer.write_header_to_file()
    writer.write_kv_data_to_file()
    writer.write_tensors_to_file()
    writer.close()
    logger.info("wrote %d tensors (%d skipped) -> %s", written, skipped, out_path)
    return out_path

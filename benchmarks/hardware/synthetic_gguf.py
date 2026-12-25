"""Writes a tiny llama-architecture GGUF with random weights and a byte vocabulary (#10).

It checks the server protocol with a real runtime. Its output is noise, so it says nothing about
quality. Its speed holds only for this shape and says nothing about a named model.
Needs `gguf` and `numpy`:  python3 synthetic_gguf.py OUT.gguf [WIDTH HEADS LAYERS FF]
"""
import sys

import gguf
import numpy as np

DEFAULT, CTX = [64, 4, 2, 128], 32768
TEMPLATE = "{% for m in messages %}<{{ m.role }}>{{ m.content }}\n{% endfor %}<assistant>"


def main(out: str, shape: list[int]) -> None:
    EMBD, HEADS, LAYERS, FF = shape or DEFAULT
    rng = np.random.default_rng(7)
    w = gguf.GGUFWriter(out, "llama")
    w.add_name("dsi-synthetic")
    w.add_context_length(CTX)
    w.add_embedding_length(EMBD)
    w.add_block_count(LAYERS)
    w.add_feed_forward_length(FF)
    w.add_head_count(HEADS)
    w.add_head_count_kv(HEADS)
    w.add_layer_norm_rms_eps(1e-5)
    w.add_rope_dimension_count(EMBD // HEADS)
    tokens = [b"<unk>", b"<s>", b"</s>"] + [f"<0x{b:02X}>".encode() for b in range(256)]
    kinds = [gguf.TokenType.UNKNOWN, gguf.TokenType.CONTROL, gguf.TokenType.CONTROL] + [gguf.TokenType.BYTE] * 256
    # Printable pieces, so that a grammar can choose text.
    for c in range(32, 127):
        tokens.append(("\u2581" if c == 32 else chr(c)).encode())
        kinds.append(gguf.TokenType.NORMAL)
    w.add_tokenizer_model("llama")
    w.add_token_list(tokens)
    w.add_token_scores([0.0] * len(tokens))
    w.add_token_types(kinds)
    w.add_bos_token_id(1)
    w.add_eos_token_id(2)
    w.add_unk_token_id(0)
    w.add_chat_template(TEMPLATE)

    def add(name: str, *shape: int) -> None:
        w.add_tensor(name, (rng.standard_normal(shape) * 0.05).astype(np.float32))

    add("token_embd.weight", len(tokens), EMBD)
    w.add_tensor("output_norm.weight", np.ones(EMBD, np.float32))
    add("output.weight", len(tokens), EMBD)
    for i in range(LAYERS):
        w.add_tensor(f"blk.{i}.attn_norm.weight", np.ones(EMBD, np.float32))
        w.add_tensor(f"blk.{i}.ffn_norm.weight", np.ones(EMBD, np.float32))
        for n in ("attn_q", "attn_k", "attn_v", "attn_output"):
            add(f"blk.{i}.{n}.weight", EMBD, EMBD)
        add(f"blk.{i}.ffn_gate.weight", FF, EMBD)
        add(f"blk.{i}.ffn_up.weight", FF, EMBD)
        add(f"blk.{i}.ffn_down.weight", EMBD, FF)
    w.write_header_to_file()
    w.write_kv_data_to_file()
    w.write_tensors_to_file()
    w.close()


if __name__ == "__main__":
    main(sys.argv[1], [int(x) for x in sys.argv[2:6]])

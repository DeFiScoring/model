"""Made-up candidates, hosts and a stub runtime for the tests."""

from dsi_eval.core.errors import DsiError

H = "a" * 64
LOAD = {"context_tokens": 10_000, "requests": 1}
EXACT = 10_400_000_000  # 8e9 weights + 1e9 cache + (1e9 + 0.4e9) overhead
UNKNOWN = {"v": None, "state": "unknown"}


def est(value):
    return {"v": value, "state": "estimated", "how": "assumption"}


def model(**over):
    return {
        "id": "synthetic",
        "feasibility_only": False,
        "upstream": {"repo": "example/m", "revision": "b" * 40},
        "files": [{"path": "m", "size_bytes": 1, "sha256": H}],
        "tokenizer_sha256": H,
        "template_sha256": H,
        "licence": {"spdx": "MIT", "obligations": "notice", "reviewed": True},
        "parameters": {"total": est(16e9), "active": est(16e9)},
        "quant": {"label": "q4", "nominal_bits": 4},
        "weights_bytes": est(8e9),
        "kv_bytes_per_token": est(100_000),
        "max_context_tokens": est(100_000),
        "runtimes": {"llama.cpp": "source"},
        **over,
    }


def host(size, **over):
    return {"id": "h", "machine": "machine.h", "kind": "discrete", "memory_bytes": est(size), "usable_fraction": est(1), **over}


class StubServer:
    """Not a model. It answers with the number of words, so the harness can be checked."""

    pid = None
    cold_load_ms = 12.5

    def __init__(self, log):
        self.log = log

    def generate(self, prompt, max_output_tokens):
        self.log.append((prompt, max_output_tokens))
        return {"tokens_in": len(prompt) // 4, "tokens_out": max_output_tokens, "ttft_ms": 0.0}

    def stop(self):
        self.log.append("stop")


class StubLauncher:
    stub = True

    def __init__(self, error=None):
        self.error, self.log = error, []

    def launch(self, target, *, context_tokens, parallel):
        self.log.append("launch")
        if self.error:
            raise DsiError(*self.error)
        return StubServer(self.log)

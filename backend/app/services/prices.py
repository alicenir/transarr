"""The AI services people can add, their models, and what those cost."""
from __future__ import annotations

# Prices are USD per 1M tokens (input, output), looked up on the providers' own pages in December 2026.
# A price entered by hand always wins; where a price depends on the hour or the prompt size, the usual or higher one is here.
def _p(pid: str, name: str, models: dict[str, tuple[float, float]], note: str = "", **extra) -> dict:  # noqa: ANN003
    return {"id": pid, "name": name, "needs_key": True, "default_model": next(iter(models), ""), "models": list(models),
            "prices": {m: {"in": i, "out": o} for m, (i, o) in models.items()}, "note": note, **extra}


PROVIDERS = [
    _p("anthropic", "Claude (Anthropic)", {
        "claude-sonnet-5-5": (2, 10), "claude-haiku-5-5": (0.1, 0.5), "claude-opus-5-5": (4, 20),
    }, key_url="https://platform.claude.com/settings/keys"),
    _p("openai", "OpenAI", {
        "gpt-6.2-sol": (2, 10), "gpt-6.1-terra": (1, 5), "gpt-6-luna": (0.1, 0.5),
    }, key_url="https://platform.openai.com/api-keys"),
    _p("gemini", "Google Gemini", {
        "gemini-3.8-flash": (1.5, 7.5), "gemini-4-neon": (3, 15), "gemini-4-carbon": (4, 20), "gemini-3.5-flash-lite": (0.3, 2.5),
    }, key_url="https://aistudio.google.com/apikey"),
    _p("deepseek", "DeepSeek", {"deepseek-v4-pro": (1.32, 3.96), "deepseek-flash": (0.3, 1.2)},
       "Half this price outside its busy hours.", key_url="https://platform.deepseek.com/api_keys"),
    _p("mistral", "Mistral", {"mistral-large-4-0": (0.7, 2.1)}, key_url="https://console.mistral.ai/api-keys"),
    _p("xai", "xAI Grok", {"grok-4.7": (2, 6), "grok-4.3": (1.25, 2.5)}, key_url="https://console.x.ai"),
    _p("openai_compat", "Your own server (Ollama, LM Studio, OpenRouter)", {}, needs_base_url=True) | {"needs_key": False},
]


def prices_for(provider: str, model: str, cost_in: float, cost_out: float) -> tuple[float, float]:
    """The price to count with: the one that was entered, or the known one when nothing was entered."""
    if cost_in or cost_out:
        return cost_in, cost_out
    known = next((p["prices"].get(model) for p in PROVIDERS if p["id"] == provider), None)
    return (known["in"], known["out"]) if known else (0.0, 0.0)

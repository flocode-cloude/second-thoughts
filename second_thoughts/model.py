"""Access to the language model. Replaceable: here it is Claude Code with your own plan."""
from __future__ import annotations

import json
import os
import subprocess
import tempfile
from dataclasses import dataclass, field


class ModelError(RuntimeError):
    """No answer, for example because a limit is reached. The report stays open."""


@dataclass
class ClaudeCode:
    model: str = "haiku"
    effort: str = ""
    usage: dict[str, float] = field(default_factory=lambda: {"calls": 0, "tokens_in": 0, "tokens_out": 0, "dollars": 0.0})

    def __call__(self, instructions: str, text: str, schema: dict) -> dict:
        # No tools, no personal settings, no MCP: the model can only answer
        command = ["claude", "-p", "--model", self.model, "--tools", "", "--strict-mcp-config", "--setting-sources", "",
                  "--disable-slash-commands", "--no-session-persistence", "--system-prompt", instructions,
                  "--output-format", "json", "--json-schema", json.dumps(schema)]
        if self.effort:
            command += ["--effort", self.effort]
        # An API key in the environment would cause costs instead of using the plan
        environment = {k: v for k, v in os.environ.items() if not k.startswith("ANTHROPIC_")}
        with tempfile.TemporaryDirectory() as empty:
            try:
                r = subprocess.run(command, input=text, capture_output=True, text=True, timeout=120, cwd=empty, env=environment)
            except subprocess.TimeoutExpired:
                raise ModelError("timed out") from None
        try:
            d = json.loads(r.stdout)
        except ValueError:
            raise ModelError((r.stderr or r.stdout).strip()[:300]) from None
        u = d.get("usage") or {}
        self.usage["calls"] += 1
        self.usage["tokens_in"] += sum(u.get(k) or 0 for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        self.usage["tokens_out"] += u.get("output_tokens") or 0
        self.usage["dollars"] += d.get("total_cost_usd") or 0
        if d.get("is_error"):
            raise ModelError(str(d.get("result") or d.get("subtype"))[:300])
        if not isinstance(d.get("structured_output"), dict):
            raise ModelError("Answer not in the requested format")  # its text may quote content
        return d["structured_output"]

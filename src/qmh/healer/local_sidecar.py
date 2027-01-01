"""Optional offline, no-gradient Transformers patch generation."""

import re
from pathlib import Path

from ..safety import repo_context

_HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(?: .*)?$")
_PHRASINGS = (
    "Fix a small diagnostic in the supplied file; produce only one unified diff.",
    "Resolve the simple lint or type issue using only the minimal patch for this file.",
    "Return a one-file unified patch for the narrow requested correction; leave all other code intact.",
)


def apply_patch(path, original, patch):
    lines = patch.splitlines()
    if lines[:2] != ["--- a/" + path, "+++ b/" + path] or len(lines) < 4 or len(lines) > 15:
        return None
    source = original.splitlines()
    output = []
    position = 0
    index = 2
    while index < len(lines):
        match = _HUNK.fullmatch(lines[index])
        if match is None:
            return None
        old, count, new, new_count = (int(part) if part is not None else 1 for part in match.groups())
        start = old - 1 if count else old
        expected_new = new - 1 if new_count else new
        if not position <= start <= len(source) or len(output) + start - position != expected_new:
            return None
        output.extend(source[position:start])
        position = start
        index += 1
        consumed = produced = 0
        while index < len(lines) and not lines[index].startswith("@@ "):
            line = lines[index]
            tag, content = line[:1], line[1:]
            if tag not in (" ", "-", "+"):
                return None
            if tag in (" ", "-"):
                if position >= len(source) or source[position] != content:
                    return None
                position += 1
                consumed += 1
            if tag in (" ", "+"):
                output.append(content)
                produced += 1
            index += 1
        if consumed != count or produced != new_count:
            return None
    output.extend(source[position:])
    return "\n".join(output) + ("\n" if original.endswith("\n") else "")


class LocalSidecar:
    def __init__(self, weights, delta=None, *, device="cuda"):
        try:
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer
        except ImportError as exc:
            raise ValueError("Install the optional GPU dependencies in the QMH Python environment") from exc
        if device == "cuda" and not torch.cuda.is_available():
            raise ValueError("CUDA is not available to PyTorch")
        path = str(Path(weights).resolve(strict=True))
        self.torch = torch
        self.tokenizer = AutoTokenizer.from_pretrained(path, local_files_only=True, trust_remote_code=False)
        self.model = AutoModelForCausalLM.from_pretrained(path, local_files_only=True, trust_remote_code=False,
                                                          use_safetensors=True, dtype="auto").to(device).eval()
        self.device = device
        self.delta = None
        if delta is not None:
            from safetensors.torch import load_file

            tensor = load_file(str(delta), device=device)["delta"]
            head = self.model.get_output_embeddings()
            if tensor.ndim != 1 or tensor.numel() != head.weight.shape[-1] or not torch.isfinite(tensor).all():
                raise ValueError("Expected a finite delta tensor matching the pre-lm_head hidden width")
            self.delta = tensor.to(head.weight.dtype)

    def candidate(self, path, original, diagnostic):
        if len(original.encode()) > 10_000 or "\n" in path:
            return None
        prefix = f"--- a/{path}\n+++ b/{path}\n"
        data = repo_context(diagnostic[:300] + "\n" + original, truncate=False)
        if not data:
            return None
        # Choose from three fixed instruction forms. Only two generations per file are attempted.
        offset = sum(path.encode()) % len(_PHRASINGS)
        for attempt in range(2):
            phrase = _PHRASINGS[(offset + attempt) % len(_PHRASINGS)]
            prompt = phrase + "\n" + data + "\nPatch:\n" + prefix
            inputs = self.tokenizer(prompt, return_tensors="pt").to(self.device)
            hook = None
            first = True
            if self.delta is not None:
                def add_delta(_module, arguments):
                    nonlocal first
                    if not first:
                        return None
                    first = False
                    hidden = arguments[0].clone()
                    hidden[..., -1, :] += self.delta
                    return (hidden, *arguments[1:])

                hook = self.model.get_output_embeddings().register_forward_pre_hook(add_delta)
            try:
                with self.torch.inference_mode():
                    generated = self.model.generate(**inputs, do_sample=False, max_new_tokens=160,
                                                    pad_token_id=self.tokenizer.eos_token_id)
            finally:
                if hook is not None:
                    hook.remove()
            tail = self.tokenizer.decode(generated[0, inputs.input_ids.shape[-1]:], skip_special_tokens=True)
            result = apply_patch(path, original, prefix + tail)
            if result is not None and result != original:
                return result
        return None

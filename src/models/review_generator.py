"""
Turns static-analysis + security findings into natural-language review
comments and summaries, using an open-source instruction-tuned seq2seq
model (google/flan-t5-base by default).

Loads the tokenizer/model directly via AutoTokenizer/AutoModelForSeq2SeqLM
and calls .generate() ourselves, rather than using the
pipeline("text2text-generation", ...) shortcut — some `transformers`
releases have removed that task string, and this avoids depending on it
existing at all.
"""
from functools import lru_cache
from typing import Dict, List, Optional

import torch
from transformers import AutoTokenizer, AutoModelForSeq2SeqLM

from src.config import settings


class ReviewGenerator:
    def __init__(self, model_name: str = None, device: int = None):
        self.model_name = model_name or settings.REVIEW_LLM_MODEL
        device_setting = settings.DEVICE if device is None else device
        self._torch_device = "cuda" if device_setting >= 0 and torch.cuda.is_available() else "cpu"
        self.tokenizer = AutoTokenizer.from_pretrained(self.model_name)
        self.model = AutoModelForSeq2SeqLM.from_pretrained(self.model_name)
        self.model.to(self._torch_device)
        self.model.eval()

    def _run_model(self, prompt: str, max_new_tokens: int = 200) -> str:
        inputs = self.tokenizer(
            prompt, return_tensors="pt", truncation=True, max_length=512
        ).to(self._torch_device)
        with torch.no_grad():
            output_ids = self.model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                num_beams=4,
                no_repeat_ngram_size=3,
                early_stopping=True,
            )
        return self.tokenizer.decode(output_ids[0], skip_special_tokens=True).strip()

    def summarize_diff(self, filename: str, patch: Optional[str]) -> str:
        """One or two sentences on what a diff hunk appears to do."""
        if not patch:
            return "No diff available to summarize (binary file or unchanged content)."
        patch = patch[: settings.MAX_DIFF_CHARS_FOR_LLM]
        prompt = (
            f"Summarize in 1-2 sentences what this code change to '{filename}' does. "
            f"Diff:\n{patch}"
        )
        return self._run_model(prompt, max_new_tokens=80)

    def generate_review_comment(
        self,
        filename: str,
        patch: Optional[str],
        static_findings: List[Dict],
        security_findings: List[Dict],
    ) -> str:
        """Produce a short, human-readable review comment for one file,
        grounded in the deterministic findings already detected — the model
        explains and prioritizes, it doesn't invent new issues."""
        if not static_findings and not security_findings:
            return "No automated issues detected in this file. Looks clean from a static-analysis standpoint."

        issue_lines = []
        for f in security_findings[:5]:
            issue_lines.append(f"[SECURITY/{f['severity']}] line {f['line']}: {f['message']}")
        for f in static_findings[:5]:
            issue_lines.append(f"[{f['severity']}] line {f['line']}: {f['message']}")
        issues_text = "\n".join(issue_lines)

        patch_excerpt = (patch or "")[: settings.MAX_DIFF_CHARS_FOR_LLM]
        prompt = (
            f"You are a senior software engineer reviewing a pull request. "
            f"File: {filename}. "
            f"Automated analysis found these issues:\n{issues_text}\n"
            f"Diff excerpt:\n{patch_excerpt}\n"
            f"Write a short, constructive code review comment (3-5 sentences) covering the "
            f"most important issues first and suggesting concrete fixes."
        )
        return self._run_model(prompt, max_new_tokens=220)

    def generate_pr_summary(self, file_summaries: List[str], total_critical: int, total_high: int, total_other: int) -> str:
        """Overall PR-level summary paragraph."""
        joined = " ".join(file_summaries)[: settings.MAX_DIFF_CHARS_FOR_LLM]
        prompt = (
            f"Write a concise overall pull request review summary (3-4 sentences) given these "
            f"per-file change summaries: {joined} "
            f"The automated analysis found {total_critical} critical, {total_high} high, and "
            f"{total_other} lower-severity issues in total. Mention whether this PR looks safe "
            f"to merge or needs changes first."
        )
        return self._run_model(prompt, max_new_tokens=160)


@lru_cache(maxsize=1)
def get_review_generator() -> ReviewGenerator:
    return ReviewGenerator()

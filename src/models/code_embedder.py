"""
Computes code embeddings with a pretrained encoder (microsoft/codebert-base
by default) to flag likely-duplicated code blocks across the files changed
in a PR — a cheap, useful "DRY" signal that doesn't require a fine-tuned
classification head (we only use the base encoder's mean-pooled hidden
states, which are meaningful straight out of pretraining).
"""
from functools import lru_cache
from itertools import combinations
from typing import Dict, List, Tuple

import torch
from transformers import AutoTokenizer, AutoModel

from src.config import settings


class CodeEmbedder:
    def __init__(self, model_name: str = None, device: int = None):
        self.model_name = model_name or settings.CODE_EMBEDDING_MODEL
        device_setting = settings.DEVICE if device is None else device
        self._torch_device = "cuda" if device_setting >= 0 and torch.cuda.is_available() else "cpu"
        self.tokenizer = AutoTokenizer.from_pretrained(self.model_name)
        self.model = AutoModel.from_pretrained(self.model_name)
        self.model.to(self._torch_device)
        self.model.eval()

    def embed(self, code: str) -> torch.Tensor:
        inputs = self.tokenizer(
            code, return_tensors="pt", truncation=True, max_length=256, padding=True
        ).to(self._torch_device)
        with torch.no_grad():
            outputs = self.model(**inputs)
        # Mean-pool token embeddings (masking padding) for a single vector per snippet.
        mask = inputs["attention_mask"].unsqueeze(-1).float()
        summed = (outputs.last_hidden_state * mask).sum(dim=1)
        counts = mask.sum(dim=1).clamp(min=1e-9)
        return (summed / counts).squeeze(0)

    @staticmethod
    def cosine_similarity(a: torch.Tensor, b: torch.Tensor) -> float:
        return torch.nn.functional.cosine_similarity(a.unsqueeze(0), b.unsqueeze(0)).item()

    def find_duplicates(self, snippets: Dict[str, str]) -> List[Tuple[str, str, float]]:
        """snippets: {label (e.g. 'file.py:func_name'): code}. Returns pairs
        above the similarity threshold, sorted by similarity descending."""
        labels = list(snippets.keys())
        if len(labels) < 2:
            return []
        embeddings = {label: self.embed(snippets[label]) for label in labels}
        matches = []
        for a, b in combinations(labels, 2):
            sim = self.cosine_similarity(embeddings[a], embeddings[b])
            if sim >= settings.DUPLICATE_CODE_SIMILARITY_THRESHOLD:
                matches.append((a, b, round(sim, 4)))
        return sorted(matches, key=lambda x: x[2], reverse=True)


@lru_cache(maxsize=1)
def get_code_embedder() -> CodeEmbedder:
    return CodeEmbedder()

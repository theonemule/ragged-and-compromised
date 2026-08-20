"""Azure AI Foundry client helpers for chat, classification, and embeddings."""

from __future__ import annotations

import json
import re
import sys
from typing import Any, Dict, List

from openai import AzureOpenAI

# API version that supports gpt-5-nano and text-embedding-3-small
_API_VERSION = "2025-04-01-preview"


class AzureFoundryClient:
    """Thin wrapper around Azure AI Foundry deployments via the OpenAI SDK.

    The rest of the repository works with this interface instead of importing
    the SDK directly. That keeps model/deployment naming and API-version details
    in one place.
    """

    def __init__(
        self,
        endpoint: str,
        api_key: str,
        chat_model: str,
        embedding_model: str,
    ) -> None:
        """Create an SDK client bound to one chat and one embedding deployment."""
        self.chat_model = chat_model
        self.embedding_model = embedding_model.strip()
        self._client = AzureOpenAI(
            azure_endpoint=endpoint.rstrip("/"),
            api_key=api_key,
            api_version=_API_VERSION,
        )

    def chat(
        self,
        system_prompt: str,
        user_message: str,
    ) -> str:
        """Send a chat completion request and return the text response."""
        response = self._client.chat.completions.create(
            model=self.chat_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_message},
            ],
        )
        return response.choices[0].message.content

    def classify(self, system_prompt: str, text: str) -> Dict[str, Any]:
        """Run a JSON-oriented classifier prompt.

        Defense modules ask the model for strict JSON, but chat models may wrap
        JSON in markdown or explanatory text. This method extracts the first JSON
        object and returns an empty dict when parsing or the model call fails.
        """
        try:
            response = self._client.chat.completions.create(
                model=self.chat_model,
                messages=[
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": text},
                ],
                max_completion_tokens=800,
            )
            raw = response.choices[0].message.content or "{}"
            # Extract first JSON object from the response (handles markdown fences / preamble)
            m = re.search(r"\{[\s\S]*\}", raw)
            return json.loads(m.group(0)) if m else {}
        except Exception as exc:
            print(f"[classify ERROR] {exc}", file=sys.stderr, flush=True)
            return {}

    def embed(self, texts: List[str]) -> List[List[float]]:
        """Embed one or more text chunks with the configured embedding model."""
        response = self._client.embeddings.create(
            model=self.embedding_model,
            input=texts,
        )
        return [item.embedding for item in response.data]

"""Adapters: plug our model gateway into popular open-source frameworks.

Why: LlamaIndex, RAGAS and NeMo Guardrails each expect "an LLM object" of their own type. Instead of
giving every framework its own API key and its own model settings, we wrap the ONE gateway
(common/llm.py). Every call made by a framework then gets the same routing, fallback, rate-limit
pacing, cost logging (runs/traces.jsonl) and caching as the rest of the course.

This file is the same in the Google track (Gemini) and the Microsoft track (Azure OpenAI): only the
gateway underneath is different. Each framework is imported only when you use its adapter.

    from common.adapters import llamaindex_llm, llamaindex_embedding   # Module 3
    from common.adapters import ragas_llm, ragas_embedding             # Module 5
    from common.adapters import nemo_llm                               # Module 6
"""
from __future__ import annotations

import asyncio
import inspect
from dataclasses import dataclass

from .llm import get_gateway


# ---------------------------------------------------------------------------------------------------------
# 1. Three plain functions that work with either gateway (Gemini ChatResult or Azure OpenAI ChatCompletion)
# ---------------------------------------------------------------------------------------------------------
@dataclass
class Reply:
    text: str
    model: str
    prompt_tokens: int
    completion_tokens: int


def complete(messages: list[dict], task: str = "default", **kw) -> Reply:
    """Send chat messages through the gateway; return text and token counts."""
    r = get_gateway().chat(messages, task=task, **kw)
    if hasattr(r, "choices"):                       # Microsoft track: OpenAI ChatCompletion
        u = r.usage
        return Reply(r.choices[0].message.content or "", r.model,
                     u.prompt_tokens if u else 0, u.completion_tokens if u else 0)
    return Reply(r.text or "", r.model, r.usage.prompt_tokens, r.usage.completion_tokens)   # Google track


def parse(messages: list[dict], schema, task: str = "extraction"):
    """Structured output: returns an instance of the Pydantic class `schema`."""
    obj, _ = get_gateway().parse(messages, schema, task=task)
    return obj


def embed(texts: list[str], kind: str = "document") -> list[list[float]]:
    """Embed texts. kind = 'document' or 'query' (used by Gemini embeddings; ignored by Azure)."""
    gw = get_gateway()
    if "kind" in inspect.signature(gw.embed).parameters:
        return gw.embed(texts, kind=kind)
    return gw.embed(texts)


# ---------------------------------------------------------------------------------------------------------
# 2. LlamaIndex (Module 3): an LLM and an embedding model
# ---------------------------------------------------------------------------------------------------------
def llamaindex_llm(task: str = "rag"):
    from llama_index.core.base.llms.types import (ChatMessage, ChatResponse, CompletionResponse, LLMMetadata,
                                                  MessageRole)
    from llama_index.core.llms import CustomLLM
    from llama_index.core.llms.callbacks import llm_chat_callback, llm_completion_callback

    class GatewayLLM(CustomLLM):
        """A LlamaIndex LLM whose calls go through our gateway."""
        task: str = "rag"

        @property
        def metadata(self) -> LLMMetadata:
            return LLMMetadata(context_window=128_000, num_output=1500, is_chat_model=True,
                               model_name=f"gateway/{self.task}")

        @llm_completion_callback()
        def complete(self, prompt: str, formatted: bool = False, **kw) -> CompletionResponse:
            return CompletionResponse(text=complete([{"role": "user", "content": prompt}], task=self.task).text)

        @llm_completion_callback()
        def stream_complete(self, prompt: str, formatted: bool = False, **kw):
            text = self.complete(prompt).text       # the gateway answers in one piece; stream it as one chunk
            yield CompletionResponse(text=text, delta=text)

        @llm_chat_callback()
        def chat(self, messages, **kw) -> ChatResponse:
            msgs = [{"role": "assistant" if m.role == MessageRole.ASSISTANT else
                     "system" if m.role == MessageRole.SYSTEM else "user", "content": m.content or ""}
                    for m in messages]
            r = complete(msgs, task=self.task)
            return ChatResponse(message=ChatMessage(role=MessageRole.ASSISTANT, content=r.text))

    return GatewayLLM(task=task)


def llamaindex_embedding():
    from llama_index.core.base.embeddings.base import BaseEmbedding

    class GatewayEmbedding(BaseEmbedding):
        """A LlamaIndex embedding model whose calls go through our gateway."""

        def _get_query_embedding(self, query: str) -> list[float]:
            return embed([query], kind="query")[0]

        async def _aget_query_embedding(self, query: str) -> list[float]:
            return await asyncio.to_thread(self._get_query_embedding, query)

        def _get_text_embedding(self, text: str) -> list[float]:
            return embed([text], kind="document")[0]

        def _get_text_embeddings(self, texts: list[str]) -> list[list[float]]:
            return embed(texts, kind="document")

    return GatewayEmbedding(model_name="gateway-embedding", embed_batch_size=50)


# ---------------------------------------------------------------------------------------------------------
# 3. RAGAS (Module 5): an LLM that returns structured output, and an embedding model
# ---------------------------------------------------------------------------------------------------------
def ragas_llm(task: str = "judge"):
    from ragas.llms.base import InstructorBaseRagasLLM

    class GatewayRagasLLM(InstructorBaseRagasLLM):
        """RAGAS asks for answers in a Pydantic shape; the gateway's structured output provides them."""

        def __init__(self, task: str):
            self.task = task
            self.is_async = False

        def generate(self, prompt: str, response_model):
            return parse([{"role": "user", "content": prompt}], response_model, task=self.task)

        async def agenerate(self, prompt: str, response_model):
            return await asyncio.to_thread(self.generate, prompt, response_model)

    return GatewayRagasLLM(task)


def ragas_embedding():
    from ragas.embeddings.base import BaseRagasEmbedding

    class GatewayRagasEmbedding(BaseRagasEmbedding):
        def embed_text(self, text: str, **kw) -> list[float]:
            return embed([text], kind="document")[0]

        async def aembed_text(self, text: str, **kw) -> list[float]:
            return await asyncio.to_thread(self.embed_text, text)

        def embed_texts(self, texts: list[str], **kw) -> list[list[float]]:
            return embed(list(texts), kind="document")

        async def aembed_texts(self, texts: list[str], **kw) -> list[list[float]]:
            return await asyncio.to_thread(self.embed_texts, texts)

    return GatewayRagasEmbedding()


# ---------------------------------------------------------------------------------------------------------
# 4. NeMo Guardrails (Module 6): an object that follows NeMo's LLMModel protocol
# ---------------------------------------------------------------------------------------------------------
def nemo_llm(task: str = "classification"):
    from nemoguardrails.types import LLMResponse, LLMResponseChunk, UsageInfo

    class GatewayNemoLLM:
        """NeMo Guardrails calls generate_async(prompt) for its checks and for the main answer."""

        def __init__(self, task: str):
            self.task = task

        @staticmethod
        def _messages(prompt) -> list[dict]:
            if isinstance(prompt, str):
                return [{"role": "user", "content": prompt}]
            out = []
            for m in prompt:
                role = getattr(m.role, "value", str(m.role))
                role = "assistant" if role in ("assistant", "bot") else "system" if role == "system" else "user"
                content = m.content if isinstance(m.content, str) else str(m.content or "")
                out.append({"role": role, "content": content})
            return out

        async def generate_async(self, prompt, *, stop=None, **kwargs) -> LLMResponse:
            r = await asyncio.to_thread(complete, self._messages(prompt), self.task)
            text = r.text
            for s in stop or []:                     # the gateway has no stop setting: cut the text instead
                if s and s in text:
                    text = text[: text.index(s)]
            return LLMResponse(content=text, model=r.model, finish_reason="stop",
                               usage=UsageInfo(input_tokens=r.prompt_tokens, output_tokens=r.completion_tokens,
                                               total_tokens=r.prompt_tokens + r.completion_tokens))

        async def stream_async(self, prompt, *, stop=None, **kwargs):
            r = await self.generate_async(prompt, stop=stop, **kwargs)
            yield LLMResponseChunk(delta_content=r.content, model=r.model, finish_reason="stop", usage=r.usage)

        @property
        def model_name(self) -> str:
            return f"gateway/{self.task}"

        @property
        def provider_name(self) -> str | None:
            return "crisil-gateway"

        @property
        def provider_url(self) -> str | None:
            return None

    return GatewayNemoLLM(task)

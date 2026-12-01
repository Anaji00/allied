"""Where AI answers come from.

Every feature asks for one of two things: free text, or JSON that fits a
pydantic model. The provider decides which engine produces it:

- ``groq`` (default): Groq's free tier over its OpenAI-compatible API. Fast
  and free, but rate limited (per minute and per day) and prompts are sent to
  Groq (US servers; nothing kept by default). Structured answers use strict
  JSON-schema output. A rate-limited call can fall back to AI_FALLBACK_PROVIDER.
- ``ollama``: local models, nothing leaves the building and nothing is
  billed, but slow on a CPU. Structured answers use Ollama's ``format``.
- ``claude``: the Anthropic API, for when local models are not good enough
  (drawings as images, careful translation). Needs ANTHROPIC_API_KEY and the
  ``anthropic`` package; never the default.
- ``off``: every call raises AIUnavailableError, so features say plainly that
  AI is off instead of returning something that looks like an answer.

Providers never decide anything; callers validate what comes back and keep a
person in the loop for anything binding.
"""

import base64
import copy
import json
import random
import time
from typing import Any, Dict, List, Optional, Type, TypeVar

import httpx
from pydantic import BaseModel, ValidationError

from app.config import settings
from app.core.logging import logger

T = TypeVar("T", bound=BaseModel)


class AIUnavailableError(Exception):
    """AI could not answer: switched off, engine down, model missing, or a bad answer."""


class AIRateLimitedError(AIUnavailableError):
    """The engine's usage limit is reached for now; another engine may still answer."""

    def __init__(self, message: str = "", retry_after: float = 0.0):
        super().__init__(message)
        self.retry_after = retry_after


class AIEngineDownError(AIUnavailableError):
    """The engine failed for a reason another engine may not share: an outage, a timeout,
    or a request too large for its limits. A fallback engine is tried."""


def _inline_refs(schema: Dict[str, Any]) -> Dict[str, Any]:
    """Resolves $ref/$defs so engines with simple schema support accept it."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(copy.deepcopy(defs[node["$ref"].split("/")[-1]]))
            return {k: walk(v) for k, v in node.items() if k != "$defs"}
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)


# Groq's strict JSON schema mode does not list these; sending them risks a refusal on
# every call. pydantic validates them on the answer anyway.
_UNSUPPORTED_STRICT = {"default", "title", "minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum",
                       "multipleOf", "pattern", "format", "minLength", "maxLength", "minItems", "maxItems"}


def _strict_schema(schema: Dict[str, Any]) -> Dict[str, Any]:
    """The form strict structured output needs: every object closed, every field required.

    Fields with defaults become required too; the model then fills them in,
    which pydantic accepts. Optional fields stay nullable (an anyOf with null).
    """
    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            node = {k: walk(v) for k, v in node.items() if k not in _UNSUPPORTED_STRICT}
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            return node
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(_inline_refs(schema))


def _parse(schema: Type[T], raw: str, engine: str) -> T:
    try:
        return schema.model_validate_json(raw)
    except ValidationError as exc:
        logger.warning(f"{engine} returned JSON that does not fit {schema.__name__}: {exc}")
        raise AIUnavailableError(f"The AI answer did not have the expected shape ({schema.__name__}).")


def _media_type(img: bytes) -> str:
    """The image's real type from its magic bytes; an uploaded drawing may be a JPEG."""
    if img.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if img[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if img[:4] == b"RIFF" and img[8:12] == b"WEBP":
        return "image/webp"
    return "image/png"


class AIProvider:
    name = "off"

    @property
    def model(self) -> str:
        return ""

    def status(self) -> Dict[str, Any]:
        return {"provider": self.name, "model": self.model, "ready": False, "detail": "AI is switched off."}

    def text(self, system: str, prompt: str) -> str:
        raise AIUnavailableError("AI is switched off (AI_PROVIDER=off).")

    def structured(self, system: str, prompt: str, schema: Type[T], images: Optional[List[bytes]] = None) -> T:
        raise AIUnavailableError("AI is switched off (AI_PROVIDER=off).")

    @property
    def can_see_images(self) -> bool:
        return False

    def chat(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        """One turn of a tool-using conversation, in OpenAI message format.

        Returns {"content": str, "tool_calls": [{"id", "name", "arguments": dict}]}.
        """
        raise AIUnavailableError(f"{self.name} does not support the assistant's tools.")


def _openai_calls(message: Dict[str, Any]) -> List[Dict[str, Any]]:
    calls = []
    for i, c in enumerate(message.get("tool_calls") or []):
        fn = c.get("function") or {}
        args = fn.get("arguments")
        if isinstance(args, str):
            try:
                args = json.loads(args or "{}")
            except ValueError:
                args = {"_unreadable": args[:200]}
        calls.append({"id": c.get("id") or f"call_{i}", "name": fn.get("name") or "", "arguments": args or {}})
    return calls


class OllamaProvider(AIProvider):
    name = "ollama"

    def __init__(self, host: Optional[str] = None):
        self.host = (host or settings.OLLAMA_HOST).rstrip("/")

    @property
    def model(self) -> str:
        return settings.AI_TEXT_MODEL

    @property
    def can_see_images(self) -> bool:
        return bool(settings.AI_VISION_MODEL)

    def status(self) -> Dict[str, Any]:
        try:
            tags = httpx.get(f"{self.host}/api/tags", timeout=3.0).json()
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            return {
                "provider": self.name, "model": self.model, "ready": False,
                "detail": f"Ollama is not reachable at {self.host}. Start it with `ollama serve`. ({type(exc).__name__})",
            }
        installed = {m.get("name") for m in tags.get("models", [])}
        text_ready = self.model in installed
        vision = settings.AI_VISION_MODEL
        vision_ready = bool(vision) and vision in installed
        if not text_ready:
            detail = f"Model {self.model} is not installed. Run `ollama pull {self.model}`."
        else:
            detail = f"Local model {self.model} is ready. Nothing is sent outside this network."
            if vision and not vision_ready:
                detail += f" Scanned drawings need `ollama pull {vision}`."
            elif not vision:
                detail += " Scanned drawings are off (no vision model set)."
        # Text features work without the vision model, so only the text model
        # decides overall readiness.
        return {
            "provider": self.name,
            "model": self.model,
            "vision_model": vision or None,
            "vision_ready": vision_ready,
            "ready": text_ready,
            "installed_models": sorted(m for m in installed if m),
            "detail": detail,
        }

    def _chat(self, model: str, messages: List[Dict[str, Any]], fmt: Optional[Dict[str, Any]] = None) -> str:
        body: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            # Deterministic answers: the same email should sort the same way twice.
            "options": {
                "temperature": 0,
                "num_ctx": settings.AI_CONTEXT_TOKENS,
                "num_predict": settings.AI_MAX_OUTPUT_TOKENS,
            },
        }
        if fmt is not None:
            body["format"] = fmt
        if model.startswith("qwen3"):
            body["think"] = False  # reasoning output is not wanted in a JSON answer
        try:
            response = httpx.post(f"{self.host}/api/chat", json=body, timeout=settings.AI_TIMEOUT_SECONDS)
        except httpx.TimeoutException:
            raise AIUnavailableError(f"The local model took longer than {settings.AI_TIMEOUT_SECONDS:.0f}s.")
        except httpx.TransportError as exc:
            raise AIUnavailableError(f"Ollama is not reachable at {self.host} ({exc}).")
        if response.status_code == 404:
            raise AIUnavailableError(f"Model {model} is not installed. Run `ollama pull {model}`.")
        if response.status_code >= 400:
            raise AIUnavailableError(f"Ollama returned HTTP {response.status_code}: {response.text[:200]}")
        return (response.json().get("message") or {}).get("content") or ""

    def chat(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        converted = []
        for m in messages:
            m = dict(m)
            if m.get("tool_calls"):
                m["tool_calls"] = [{"function": {"name": c["function"]["name"],
                                                 "arguments": json.loads(c["function"]["arguments"] or "{}")}}
                                   for c in m["tool_calls"]]
            converted.append(m)
        body = {"model": self.model, "messages": converted, "tools": tools, "stream": False,
                "options": {"temperature": 0, "num_ctx": settings.AI_CONTEXT_TOKENS,
                            "num_predict": settings.AI_MAX_OUTPUT_TOKENS}}
        try:
            response = httpx.post(f"{self.host}/api/chat", json=body, timeout=settings.AI_TIMEOUT_SECONDS)
        except httpx.TimeoutException:
            raise AIUnavailableError(f"The local model took longer than {settings.AI_TIMEOUT_SECONDS:.0f}s.")
        except httpx.TransportError as exc:
            raise AIUnavailableError(f"Ollama is not reachable at {self.host} ({exc}).")
        if response.status_code >= 400:
            raise AIUnavailableError(f"Ollama returned HTTP {response.status_code}: {response.text[:200]}")
        message = response.json().get("message") or {}
        return {"content": (message.get("content") or "").strip(), "tool_calls": _openai_calls(message)}

    def text(self, system: str, prompt: str) -> str:
        return self._chat(
            self.model,
            [{"role": "system", "content": system}, {"role": "user", "content": prompt}],
        ).strip()

    def structured(self, system: str, prompt: str, schema: Type[T], images: Optional[List[bytes]] = None) -> T:
        model = self.model
        user: Dict[str, Any] = {"role": "user", "content": prompt}
        if images:
            if not settings.AI_VISION_MODEL:
                raise AIUnavailableError(
                    "Reading images needs a vision model. Run `ollama pull qwen2.5vl:7b` and set AI_VISION_MODEL."
                )
            model = settings.AI_VISION_MODEL
            user["images"] = [base64.b64encode(img).decode("ascii") for img in images]
        fmt = _inline_refs(schema.model_json_schema())
        raw = self._chat(model, [{"role": "system", "content": system}, user], fmt)
        return _parse(schema, raw, "Ollama")


class GroqProvider(AIProvider):
    """Groq's OpenAI-compatible API. The free tier is rate limited per model."""

    name = "groq"

    @property
    def model(self) -> str:
        return settings.GROQ_TEXT_MODEL

    @staticmethod
    def _chain() -> List[str]:
        """The text models to try, in order: the main one, then GROQ_FALLBACK_MODELS. Groq counts the free
        tier's daily limit per model, so when one is used up the next still has its own."""
        names = [settings.GROQ_TEXT_MODEL] + [m.strip() for m in (settings.GROQ_FALLBACK_MODELS or "").split(",")]
        return list(dict.fromkeys(m for m in names if m))

    def _across(self, call):
        """Run `call(model)` on the first model that isn't out of quota. A model that reports a limit is left
        alone for as long as Groq said to wait (at most an hour), so later calls don't each waste a try on it."""
        chain = self._chain()
        now = time.monotonic()
        order = [m for m in chain if _cooling.get(m, 0) <= now] or chain[:1]
        last: Optional[AIRateLimitedError] = None
        for model in order:
            try:
                return call(model)
            except AIRateLimitedError as exc:
                last = exc
                if len(chain) > 1:
                    _cooling[model] = time.monotonic() + min(max(exc.retry_after, 30.0), 3600.0)
                    logger.warning(f"Groq limit reached on {model}; trying the next model.")
        raise last

    @property
    def can_see_images(self) -> bool:
        return bool(settings.GROQ_VISION_MODEL)

    def status(self) -> Dict[str, Any]:
        if not settings.GROQ_API_KEY:
            return {"provider": self.name, "model": self.model, "ready": False,
                    "detail": "Set GROQ_API_KEY (free at console.groq.com) to use Groq."}
        return {
            "provider": self.name,
            "model": self.model,
            "vision_model": settings.GROQ_VISION_MODEL or None,
            "vision_ready": self.can_see_images,
            "ready": True,
            "detail": (
                f"Groq free tier ({self.model}). Prompts are sent to Groq's US servers and not kept by "
                "default; free-tier limits apply per minute and per day."
            ),
        }

    def _post(self, body: Dict[str, Any]) -> Dict[str, Any]:
        """One chat completion. Waits once for a short per-minute limit; longer waits are reported."""
        if not settings.GROQ_API_KEY:
            raise AIUnavailableError("Set GROQ_API_KEY to use Groq.")
        headers = {"Authorization": f"Bearer {settings.GROQ_API_KEY}"}
        url = f"{settings.GROQ_BASE_URL.rstrip('/')}/chat/completions"
        deadline = time.monotonic() + settings.AI_TIMEOUT_SECONDS
        for attempt in range(1, 4):
            try:
                # A short connect timeout: a dead network fails fast, not after the full answer timeout.
                response = httpx.post(url, json=body, headers=headers,
                                      timeout=httpx.Timeout(settings.AI_TIMEOUT_SECONDS, connect=10.0))
            except httpx.TimeoutException:
                raise AIEngineDownError(f"Groq took longer than {settings.AI_TIMEOUT_SECONDS:.0f}s.")
            except httpx.TransportError as exc:
                raise AIEngineDownError(f"Groq is not reachable from this server ({type(exc).__name__}).")
            status = response.status_code
            if status == 429:
                wait = _retry_after(response.headers.get("retry-after"))
                if attempt == 1 and wait <= 10 and time.monotonic() + wait < deadline:
                    time.sleep(wait + random.uniform(0, 1))  # jitter, so parallel callers don't retry together
                    continue
                raise AIRateLimitedError(
                    f"Groq's free-tier limit is reached; try again in about {max(1, round(wait))}s.", retry_after=wait)
            if status in (500, 502, 503, 498):  # Groq's documented transient errors: retry, then fall back
                pause = min(8.0, 0.5 * 2 ** attempt) * random.uniform(0.5, 1.0)
                if attempt < 3 and time.monotonic() + pause < deadline:
                    time.sleep(pause)
                    continue
                raise AIEngineDownError(f"Groq is having trouble (HTTP {status}); try again shortly.")
            if status in (401, 403):
                raise AIUnavailableError("Groq rejected the key (GROQ_API_KEY).")
            if status == 413:
                raise AIEngineDownError("This is too much text for Groq's free tier in one go; shorten it.")
            if status >= 400:
                raise _GroqBadRequest(status, response.text[:300])
            return response.json()
        raise AIEngineDownError("Groq did not answer after retrying.")

    def _body(self, model: str, messages: List[Dict[str, Any]]) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "model": model,
            "messages": messages,
            "temperature": 0,  # the same email should sort the same way twice
            "max_completion_tokens": settings.AI_MAX_OUTPUT_TOKENS,
        }
        if model.startswith("openai/gpt-oss"):
            # Thinking tokens count against the answer budget and the per-minute limit.
            body["reasoning_effort"] = settings.GROQ_REASONING_EFFORT or "low"
            body["max_completion_tokens"] = settings.AI_MAX_OUTPUT_TOKENS * 2
            body["include_reasoning"] = False  # the reasoning text is never used; don't send it back
        return body

    @staticmethod
    def _content(data: Dict[str, Any]) -> str:
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            raise AIUnavailableError("The AI answer was cut off (too long); try a shorter request.")
        return ((choice.get("message") or {}).get("content") or "").strip()

    def text(self, system: str, prompt: str) -> str:
        messages = [{"role": "system", "content": system}, {"role": "user", "content": prompt}]
        try:
            return self._across(lambda m: self._content(self._post(self._body(m, messages))))
        except _GroqBadRequest as exc:
            raise AIUnavailableError(f"Groq returned HTTP {exc.status}: {exc.detail}")

    def structured(self, system: str, prompt: str, schema: Type[T], images: Optional[List[bytes]] = None) -> T:
        if images:
            if not settings.GROQ_VISION_MODEL:
                raise AIUnavailableError("Reading images needs GROQ_VISION_MODEL set.")
            return self._structured_on(settings.GROQ_VISION_MODEL, system, prompt, schema, images)   # one vision model: no chain
        return self._across(lambda m: self._structured_on(m, system, prompt, schema, None))

    def _structured_on(self, model: str, system: str, prompt: str, schema: Type[T], images: Optional[List[bytes]]) -> T:
        content: Any = prompt
        if images:
            content = [{"type": "text", "text": prompt}] + [
                {"type": "image_url", "image_url": {
                    "url": f"data:{_media_type(img)};base64,{base64.b64encode(img).decode('ascii')}"}}
                for img in images[:3]  # the vision model takes at most 3 images per request
            ]
        messages = [{"role": "system", "content": system}, {"role": "user", "content": content}]
        strict = _strict_schema(schema.model_json_schema())
        # Strict schema first. A model or schema Groq will not constrain falls
        # back to JSON mode with the schema in the prompt; pydantic still checks it.
        formats = [
            {"type": "json_schema", "json_schema": {"name": schema.__name__, "strict": True, "schema": strict}},
            {"type": "json_object"},
        ]
        last: Optional[_GroqBadRequest] = None
        if (model, schema.__name__) in _strict_refused:
            formats = formats[1:]
        for fmt in formats:
            body = self._body(model, messages if fmt["type"] == "json_schema" else [
                {"role": "system", "content": f"{system}\n\nAnswer with JSON only, matching this schema:\n"
                                              f"{json.dumps(strict)}"},
                {"role": "user", "content": content},
            ])
            body["response_format"] = fmt
            try:
                return _parse(schema, self._content(self._post(body)), "Groq")
            except _GroqBadRequest as exc:
                last = exc
                if fmt["type"] == "json_schema":
                    _strict_refused.add((model, schema.__name__))
                logger.warning(f"Groq refused {fmt['type']} for {schema.__name__} on {model}: HTTP {exc.status}")
        raise AIUnavailableError(f"Groq returned HTTP {last.status}: {last.detail}")

    def chat(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        # gpt-oss on Groq makes one tool call per turn; parallel calls are not offered.
        def one(model: str) -> Dict[str, Any]:
            body = self._body(model, messages)
            if tools:
                body["tools"] = tools
                body["tool_choice"] = "auto"
            return self._post(body)

        try:
            data = self._across(one)
        except _GroqBadRequest as exc:
            raise AIUnavailableError(f"Groq returned HTTP {exc.status}: {exc.detail}")
        choice = (data.get("choices") or [{}])[0]
        if choice.get("finish_reason") == "length":
            raise AIUnavailableError("The AI answer was cut off (too long); ask something narrower.")
        message = choice.get("message") or {}
        return {"content": (message.get("content") or "").strip(), "tool_calls": _openai_calls(message)}


_strict_refused: set = set()  # (model, schema) pairs Groq would not constrain; skip straight to JSON mode
_cooling: Dict[str, float] = {}  # Groq model -> time.monotonic() until which it is out of quota


class _GroqBadRequest(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _retry_after(value: Optional[str]) -> float:
    try:
        return max(0.0, float(value)) if value else 5.0
    except ValueError:
        return 5.0


class FallbackProvider(AIProvider):
    """The main engine, and a second one for when the first is rate limited or down."""

    def __init__(self, primary: AIProvider, fallback: AIProvider):
        self.primary, self.fallback = primary, fallback
        self.name = primary.name

    @property
    def model(self) -> str:
        return self.primary.model

    @property
    def can_see_images(self) -> bool:
        return self.primary.can_see_images or self.fallback.can_see_images

    def status(self) -> Dict[str, Any]:
        out = self.primary.status()
        out["fallback"] = {"provider": self.fallback.name, "model": self.fallback.model}
        return out

    def _run(self, call):
        try:
            return call(self.primary)
        except AIUnavailableError as exc:
            if isinstance(exc, (AIRateLimitedError, AIEngineDownError)) or not self.primary.status().get("ready"):
                logger.warning(f"{self.primary.name} unavailable ({exc}); using {self.fallback.name}.")
                return call(self.fallback)
            raise

    def text(self, system: str, prompt: str) -> str:
        return self._run(lambda p: p.text(system, prompt))

    def structured(self, system: str, prompt: str, schema: Type[T], images: Optional[List[bytes]] = None) -> T:
        return self._run(lambda p: p.structured(system, prompt, schema, images))

    def chat(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        return self._run(lambda p: p.chat(messages, tools))


class ClaudeProvider(AIProvider):
    """Anthropic API. Opt-in only: it costs money per call."""

    name = "claude"

    def __init__(self):
        try:
            import anthropic  # noqa: F401
        except ImportError:
            raise AIUnavailableError("AI_PROVIDER=claude needs the anthropic package (`pip install anthropic`).")
        self._client = None

    @property
    def model(self) -> str:
        return settings.AI_CLAUDE_MODEL

    @property
    def can_see_images(self) -> bool:
        return True

    def _api(self):
        if self._client is None:
            import anthropic

            self._client = anthropic.Anthropic(timeout=settings.AI_TIMEOUT_SECONDS)
        return self._client

    def status(self) -> Dict[str, Any]:
        import os

        has_key = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
        return {
            "provider": self.name,
            "model": self.model,
            "ready": has_key,
            "tools": False,
            "detail": (
                f"Anthropic API ({self.model}). Every call is billed."
                if has_key else "Set ANTHROPIC_API_KEY to use the Anthropic API."
            ),
        }

    def _call(self, system: str, content: List[Dict[str, Any]], schema: Optional[Type[T]] = None):
        import anthropic

        kwargs: Dict[str, Any] = dict(
            model=self.model,
            max_tokens=16000,
            system=system,
            messages=[{"role": "user", "content": content}],
            # A policy decline on one model is retried on a suitable other one.
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        try:
            if schema is not None:
                response = self._api().beta.messages.parse(output_format=schema, **kwargs)
            else:
                response = self._api().beta.messages.create(**kwargs)
        except anthropic.RateLimitError:
            raise AIUnavailableError("The Anthropic API is rate limiting this account; try again shortly.")
        except anthropic.AuthenticationError:
            raise AIUnavailableError("The Anthropic API rejected the key (ANTHROPIC_API_KEY).")
        except anthropic.APIStatusError as exc:
            raise AIUnavailableError(f"The Anthropic API returned HTTP {exc.status_code}.")
        except anthropic.APIConnectionError:
            raise AIUnavailableError("The Anthropic API is not reachable from this server.")
        if response.stop_reason == "refusal":
            raise AIUnavailableError("The model declined this request.")
        return response

    def text(self, system: str, prompt: str) -> str:
        response = self._call(system, [{"type": "text", "text": prompt}])
        return "".join(b.text for b in response.content if b.type == "text").strip()

    def structured(self, system: str, prompt: str, schema: Type[T], images: Optional[List[bytes]] = None) -> T:
        content: List[Dict[str, Any]] = [
            {
                "type": "image",
                "source": {"type": "base64", "media_type": _media_type(img), "data": base64.standard_b64encode(img).decode()},
            }
            for img in images or []
        ]
        content.append({"type": "text", "text": prompt})
        response = self._call(system, content, schema)
        parsed = getattr(response, "parsed_output", None)
        if parsed is None:
            text = "".join(b.text for b in response.content if b.type == "text")
            return _parse(schema, text, "Claude")
        return parsed


_override: Optional[AIProvider] = None


def _named(choice: str) -> AIProvider:
    choice = (choice or "").strip().lower()
    if choice == "off":
        return AIProvider()
    if choice == "claude":
        try:
            return ClaudeProvider()
        except AIUnavailableError as exc:
            logger.error(str(exc))
            return AIProvider()
    if choice == "ollama":
        return OllamaProvider()
    return GroqProvider()


class MaskingProvider(AIProvider):
    """Wraps the real provider so that no prompt, message or tool result leaves Allied with a customer or vendor name, an email, a phone number,
    an order or part number, an amount, a percentage or payment terms in it (see ai/masking.py). The answer is put back together locally, so tools
    still run with the real names. If masking cannot be proven, nothing is sent. Images cannot be masked: they follow AI_SEND_IMAGES."""

    def __init__(self, inner: AIProvider):
        self.inner = inner
        self.name = inner.name

    def __getattr__(self, item):                               # anything else the caller reads (model, host, primary...) comes from the real provider
        return getattr(self.inner, item)

    @property
    def model(self) -> str:
        return self.inner.model

    @property
    def can_see_images(self) -> bool:
        return self.inner.can_see_images and bool(settings.AI_SEND_IMAGES)

    def status(self) -> Dict[str, Any]:
        out = self.inner.status()
        out["masking"] = True
        return out

    @staticmethod
    def _masker():
        from app.services.ai.masking import Masker

        try:
            return Masker()
        except Exception as exc:  # noqa: BLE001 - if the name lists cannot be read, nothing is sent
            logger.warning("masking: could not build the name lists", exc_info=True)
            raise AIUnavailableError("Not sent to the AI: Allied's name lists could not be read, so masking could not be checked.") from exc

    def text(self, system: str, prompt: str) -> str:
        m = self._masker()
        return m.unmask(self.inner.text(m.safe(system), m.safe(prompt)))

    def structured(self, system: str, prompt: str, schema: Type[T], images: Optional[List[bytes]] = None) -> T:
        if images and not settings.AI_SEND_IMAGES:
            raise AIUnavailableError("Sending drawing images to the AI is switched off (AI_SEND_IMAGES).")
        if images:
            logger.warning("masking: %d image(s) go to the AI unmasked; only a person-checked redacted copy should be used", len(images))
        m = self._masker()
        result = self.inner.structured(m.safe(system), m.safe(prompt), schema, images)
        if not m.map:
            return result
        return schema.model_validate(m.unmask_value(result.model_dump()))

    def _mask_message(self, m, message: Dict[str, Any]) -> Dict[str, Any]:
        msg = dict(message)
        content = msg.get("content")
        if isinstance(content, str):
            msg["content"] = m.safe(content)
        elif isinstance(content, list):
            msg["content"] = [dict(p, text=m.safe(p["text"])) if isinstance(p, dict) and isinstance(p.get("text"), str) else p for p in content]
        calls = []
        for c in msg.get("tool_calls") or []:
            c = json.loads(json.dumps(c, default=str))
            fn = c.get("function") or {}
            if isinstance(fn.get("arguments"), str):
                fn["arguments"] = m.safe(fn["arguments"])
            elif isinstance(fn.get("arguments"), dict):
                masked_args = m.safe(json.dumps(fn["arguments"]))         # bare numbers too, not only strings
                try:
                    fn["arguments"] = json.loads(masked_args)
                except ValueError:
                    fn["arguments"] = masked_args                          # a placeholder where a number stood is not JSON; the provider takes the text
            calls.append(c)
        if calls:
            msg["tool_calls"] = calls
        return msg

    def chat(self, messages: List[Dict[str, Any]], tools: List[Dict[str, Any]]) -> Dict[str, Any]:
        m = self._masker()
        out = self.inner.chat([self._mask_message(m, x) for x in messages], tools)
        return {"content": m.unmask(out.get("content") or ""),
                "tool_calls": [dict(c, arguments=m.unmask_value(c.get("arguments") or {})) for c in out.get("tool_calls") or []]}


def get_provider() -> AIProvider:
    """The configured provider, read at call time so settings changes apply. Every hosted engine is wrapped so its input is masked."""
    if _override is not None:
        return _override
    if settings.AI_LOCAL_ONLY:
        return AIProvider()                           # AI is OFF: templates and rules only; no model, hosted or local, is ever called
    primary = _named(settings.AI_PROVIDER or "groq")
    fallback = (settings.AI_FALLBACK_PROVIDER or "").strip().lower()
    provider: AIProvider = FallbackProvider(primary, _named(fallback)) if fallback and fallback != primary.name else primary
    if settings.AI_MASKING_ENABLED and type(provider) is not AIProvider:
        return MaskingProvider(provider)
    return provider


def use_provider(provider: Optional[AIProvider]) -> None:
    """Swaps the provider (tests, or a one-off engine). None restores the setting."""
    global _override
    _override = provider


def to_json(value: Any) -> Any:
    """JSON-safe copy of a pydantic model or plain value, for storage."""
    if isinstance(value, BaseModel):
        return json.loads(value.model_dump_json())
    return json.loads(json.dumps(value, default=str))

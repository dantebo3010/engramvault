import os
from typing import Any, Dict, List, Optional

from engramvault.llm.base import BaseLLMProvider, LLMResponse


class OpenRouterProvider(BaseLLMProvider):
    """
    Adapter for OpenRouter (https://openrouter.ai/api/v1).
    OpenAI-compatible gateway supporting DeepSeek, Gemini, Claude, Qwen, Llama and more.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
        model: Optional[str] = None,
    ):
        super().__init__(
            api_key=api_key or os.getenv("OPENROUTER_API_KEY") or os.getenv("MEMORIA_LLM_API_KEY"),
            base_url=base_url or os.getenv("OPENROUTER_BASE_URL") or "https://openrouter.ai/api/v1",
            model=model or os.getenv("MEMORIA_LLM_MODEL") or "deepseek/deepseek-chat-v3-0324",
        )

    @property
    def provider_name(self) -> str:
        return "openrouter"

    def generate(
        self,
        messages: List[Dict[str, str]],
        system_prompt: Optional[str] = None,
        temperature: float = 0.2,
        max_tokens: int = 1024,
        timeout: int = 30,
    ) -> Optional[LLMResponse]:
        if not self.is_configured():
            return None

        formatted_messages: List[Dict[str, str]] = []
        if system_prompt:
            formatted_messages.append({"role": "system", "content": system_prompt})
        for msg in messages:
            formatted_messages.append({"role": msg.get("role", "user"), "content": msg.get("content", "")})

        url = f"{self.base_url}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "HTTP-Referer": "https://github.com/gaskb/engramvault",
            "X-Title": "EngramVault",
        }
        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": formatted_messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        data = self._send_http_request(url, headers, payload, timeout=timeout)
        if not data or "choices" not in data or not data["choices"]:
            return None

        choice = data["choices"][0]
        msg_obj = choice.get("message", {})
        text = msg_obj.get("content", "") or ""
        reasoning = msg_obj.get("reasoning") or msg_obj.get("reasoning_content")
        usage_raw = data.get("usage", {})
        usage = {
            "prompt_tokens": usage_raw.get("prompt_tokens", 0),
            "completion_tokens": usage_raw.get("completion_tokens", 0),
        }

        return LLMResponse(
            content=text.strip(),
            reasoning=reasoning.strip() if isinstance(reasoning, str) and reasoning.strip() else None,
            provider=self.provider_name,
            model=self.model,
            usage=usage,
            raw=data,
        )

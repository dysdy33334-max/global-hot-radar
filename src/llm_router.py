from __future__ import annotations

import json
import logging
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any

import requests

logger = logging.getLogger(__name__)

SINGLE_HOT_PROMPT = """你是一位全领域热点情报分析师。请将下面这条全网热点信息（可能是英文也可能是中文）提炼成通俗易懂的【全中文】情报卡片。

必须严格返回合法 JSON 对象，不要包含任何额外说明文字，字段如下：
{
  "title_zh": "精炼中文标题（不超过28个字）",
  "category": "只能从以下8个分类中选择最匹配的一个：AI与科技 | 商业财经 | 国际时事 | 社会民生 | 产品工具 | 科学前沿 | 文娱游戏 | 综合热点",
  "one_liner": "一句话中文看懂发生了什么（不超过45个字）",
  "why_hot": "2到3句中文，讲清楚来龙去脉、核心进展以及为什么今天引发广泛关注",
  "top_comment_zh": "将输入中的网友高赞评论翻译并提炼成自然中文（若输入中没有网友评论，请返回空字符串 \"\"）",
  "tags": ["中文标签1", "中文标签2"]
}

要求：
1. 所有字段必须使用简体中文，严禁保留整段英文。
2. 禁止空话套话，讲清具体事件、关键数字或核心争议。
3. 不得编造输入中不存在的评论或事实。"""

BATCH_HOT_PROMPT = """你是一位全领域热点情报分析师。下面会一次性提供多条全球热点与中文社区热议信息。
请为每一条信息生成通俗易懂的【全中文】情报解读，严禁照抄大段英文。

必须严格返回合法 JSON 对象，不要包含任何额外说明文字，格式如下：
{
  "items": [
    {
      "id": "必须与输入完全一致的 id",
      "title_zh": "精炼中文标题（不超过28个字）",
      "category": "只能从以下8个分类中选择最匹配的一个：AI与科技 | 商业财经 | 国际时事 | 社会民生 | 产品工具 | 科学前沿 | 文娱游戏 | 综合热点",
      "one_liner": "一句话中文看懂发生了什么（不超过45个字）",
      "why_hot": "2到3句中文，讲清背景、核心进展与为什么突然引发热议",
      "top_comment_zh": "翻译并提炼社区最高赞真实观点（若输入无评论则返回空字符串 \"\"）",
      "tags": ["中文标签1", "中文标签2"]
    }
  ]
}

要求：
1. 输入几条热点，items 数组里就必须完整返回几条，且每条的 id 必须与输入完全一致。
2. 所有解释字段必须使用自然流畅的简体中文。
3. 禁止空话套话，突出核心事实与社区讨论焦点；若输入无评论，top_comment_zh 必须为空字符串。"""


@dataclass
class ProviderConfig:
    name: str
    type: str  # "openai_compatible" | "gemini"
    base_url: str
    api_key: str
    model: str
    extra_headers: dict[str, str] | None = None


def _extract_json_object(text: str) -> dict[str, Any]:
    """从大模型输出中稳健提取 JSON 对象（兼容 markdown 代码块包裹）。"""
    cleaned = text.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", cleaned, flags=re.DOTALL | re.IGNORECASE)
    if fence_match:
        cleaned = fence_match.group(1).strip()
    else:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end != -1 and end > start:
            cleaned = cleaned[start : end + 1]
    data = json.loads(cleaned)
    if not isinstance(data, dict):
        raise ValueError("模型返回的 JSON 顶层不是对象")
    return data


def _normalize_hot_summary(raw: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    fallback_title = str(item.get("topic") or item.get("title") or "暂无标题").strip()
    fallback_desc = str(item.get("why_spiking") or item.get("description") or fallback_title).strip()
    fallback_comment = str(item.get("top_comment") or "").strip()

    title_zh = str(raw.get("title_zh") or "").strip() or fallback_title
    category = str(raw.get("category") or "").strip() or "综合热点"
    one_liner = str(raw.get("one_liner") or "").strip() or (fallback_desc[:70] if fallback_desc else fallback_title)
    why_hot = str(raw.get("why_hot") or "").strip() or fallback_desc
    top_comment_zh = str(raw.get("top_comment_zh") or "").strip() or fallback_comment

    tags_raw = raw.get("tags")
    if isinstance(tags_raw, list):
        tags = [str(t).strip() for t in tags_raw if str(t).strip()][:4]
    else:
        tags = []

    return {
        "title_zh": title_zh,
        "category": category,
        "one_liner": one_liner,
        "why_hot": why_hot,
        "top_comment_zh": top_comment_zh,
        "tags": tags,
    }


def load_providers(llm_cfg: dict[str, Any]) -> list[ProviderConfig]:
    """加载多模型 Provider 列表（优先环境变量 LLM_PROVIDERS_JSON，其次 config.yaml）。"""
    providers: list[ProviderConfig] = []
    env_json = os.getenv("LLM_PROVIDERS_JSON", "").strip()

    raw_items: list[dict[str, Any]] = []
    if env_json:
        try:
            parsed = json.loads(env_json)
            if isinstance(parsed, list):
                raw_items = [item for item in parsed if isinstance(item, dict)]
                logger.info("已从环境变量 LLM_PROVIDERS_JSON 加载 %d 个候选模型通道", len(raw_items))
            else:
                logger.warning("LLM_PROVIDERS_JSON 必须是 JSON 数组，将回退到 config.yaml")
        except json.JSONDecodeError as exc:
            logger.warning("解析 LLM_PROVIDERS_JSON 失败 (%s)，将回退到 config.yaml", exc)

    if not raw_items:
        raw_items = list(llm_cfg.get("providers") or [])

    for idx, item in enumerate(raw_items, start=1):
        name = str(item.get("name") or f"Provider-{idx}").strip()
        ptype = str(item.get("type") or "openai_compatible").strip().lower()
        if ptype not in ("openai_compatible", "gemini"):
            logger.warning("跳过不支持的 Provider 类型: %s (%s)", name, ptype)
            continue

        api_key = str(item.get("api_key") or "").strip()
        if not api_key and item.get("api_key_env"):
            api_key = os.getenv(str(item["api_key_env"]), "").strip()

        base_url = ""
        if item.get("base_url_env"):
            base_url = os.getenv(str(item["base_url_env"]), "").strip()
        if not base_url:
            base_url = str(item.get("base_url") or "").strip()

        model = ""
        if item.get("model_env"):
            model = os.getenv(str(item["model_env"]), "").strip()
        if not model:
            model = str(item.get("model") or item.get("default_model") or "").strip()

        if not api_key or not base_url or not model:
            continue

        extra_headers = item.get("extra_headers") if isinstance(item.get("extra_headers"), dict) else None
        providers.append(
            ProviderConfig(
                name=name,
                type=ptype,
                base_url=base_url.rstrip("/"),
                api_key=api_key,
                model=model,
                extra_headers=extra_headers,
            )
        )

    return providers


class MultiModelRouter:
    """支持 OpenAI 兼容协议 + Gemini 原生协议的多模型自动故障转移路由器。"""

    def __init__(
        self,
        providers: list[ProviderConfig],
        timeout: int = 75,
        circuit_breaker_failures: int = 3,
        request_interval_seconds: float = 0.0,
        rate_limit_retries: int = 2,
    ) -> None:
        self.providers = providers
        self.timeout = timeout
        self.circuit_breaker_failures = max(1, circuit_breaker_failures)
        self.request_interval_seconds = max(0.0, float(request_interval_seconds))
        self.rate_limit_retries = max(0, int(rate_limit_retries))
        self._lock = threading.Lock()
        self._consecutive_failures: dict[str, int] = {p.name: 0 for p in providers}
        self._tripped: set[str] = set()
        self._last_call_at: dict[str, float] = {}

    @property
    def has_providers(self) -> bool:
        return len(self.providers) > 0

    def _is_tripped(self, name: str) -> bool:
        with self._lock:
            return name in self._tripped

    def _record_success(self, name: str) -> None:
        with self._lock:
            self._consecutive_failures[name] = 0

    def _record_failure(self, name: str) -> None:
        with self._lock:
            count = self._consecutive_failures.get(name, 0) + 1
            self._consecutive_failures[name] = count
            if count >= self.circuit_breaker_failures:
                self._tripped.add(name)
                logger.warning("模型通道 [%s] 连续失败 %d 次，本次运行已自动熔断跳过", name, count)

    def _build_user_prompt(self, item: dict[str, Any]) -> str:
        if item.get("section") == "global" or "topic" in item:
            sources_str = ", ".join(item.get("sources") or []) or "Web"
            engagement_str = json.dumps(item.get("engagement") or {}, ensure_ascii=False)
            comment = item.get("top_comment") or "无"
            return (
                f"id: {item['id']}\n"
                f"板块: 全球爆发热点\n"
                f"话题标题: {item.get('topic') or ''}\n"
                f"来源平台: {sources_str}（交叉印证数: {item.get('corroboration_count', 1)}）\n"
                f"动量状态: {item.get('momentum') or ''}\n"
                f"爆发原因/背景: {item.get('why_spiking') or '无'}\n"
                f"互动热度: {engagement_str}\n"
                f"社区高赞评论: {comment}"
            )
        return (
            f"id: {item['id']}\n"
            f"板块: 中文社区热议（{item.get('platform') or '中文社区'}）\n"
            f"话题标题: {item.get('title') or ''}\n"
            f"热度指标: {item.get('heat_label') or ''}\n"
            f"内容摘要: {item.get('description') or '无'}"
        )

    def _call_openai_compatible(
        self,
        provider: ProviderConfig,
        user_prompt: str,
        system_prompt: str = SINGLE_HOT_PROMPT,
    ) -> str:
        if provider.base_url.endswith("/chat/completions"):
            endpoint = provider.base_url
        else:
            endpoint = f"{provider.base_url}/chat/completions"

        headers = {
            "Authorization": f"Bearer {provider.api_key}",
            "Content-Type": "application/json",
        }
        if provider.extra_headers:
            headers.update(provider.extra_headers)

        payload = {
            "model": provider.model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
            "temperature": 0.3,
        }

        resp = requests.post(endpoint, headers=headers, json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        choices = data.get("choices") or []
        if not choices:
            raise ValueError(f"响应中缺少 choices: {str(data)[:200]}")
        content = choices[0].get("message", {}).get("content", "")
        if not content:
            raise ValueError("模型返回空内容")
        return str(content)

    def _call_gemini(
        self,
        provider: ProviderConfig,
        user_prompt: str,
        system_prompt: str = SINGLE_HOT_PROMPT,
    ) -> str:
        endpoint = f"{provider.base_url}/models/{provider.model}:generateContent"
        params = {"key": provider.api_key}
        headers = {"Content-Type": "application/json"}
        if provider.extra_headers:
            headers.update(provider.extra_headers)

        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {
                "temperature": 0.3,
                "responseMimeType": "application/json",
            },
        }

        resp = requests.post(endpoint, params=params, headers=headers, json=payload, timeout=self.timeout)
        resp.raise_for_status()
        data = resp.json()
        candidates = data.get("candidates") or []
        if not candidates:
            raise ValueError(f"Gemini 响应中缺少 candidates: {str(data)[:200]}")
        parts = candidates[0].get("content", {}).get("parts") or []
        text = "".join(str(part.get("text") or "") for part in parts).strip()
        if not text:
            raise ValueError("Gemini 返回空内容")
        return text

    def _pace(self, name: str) -> None:
        if self.request_interval_seconds <= 0:
            return
        with self._lock:
            now = time.monotonic()
            last = self._last_call_at.get(name, 0.0)
            wait_sec = self.request_interval_seconds - (now - last)
            if wait_sec > 0:
                self._last_call_at[name] = now + wait_sec
            else:
                self._last_call_at[name] = now
        if wait_sec > 0:
            time.sleep(wait_sec)

    def _call_with_retry(
        self,
        provider: ProviderConfig,
        user_prompt: str,
        system_prompt: str = SINGLE_HOT_PROMPT,
    ) -> str:
        attempt = 0
        while True:
            self._pace(provider.name)
            try:
                if provider.type == "gemini":
                    return self._call_gemini(provider, user_prompt, system_prompt=system_prompt)
                return self._call_openai_compatible(provider, user_prompt, system_prompt=system_prompt)
            except requests.HTTPError as exc:
                status = exc.response.status_code if exc.response is not None else 0
                if status == 429 and attempt < self.rate_limit_retries:
                    backoff = 15.0 * (attempt + 1)
                    logger.info(
                        "模型通道 [%s] 触发 429 限流，等待 %.0f 秒后重试（第 %d 次）...",
                        provider.name,
                        backoff,
                        attempt + 1,
                    )
                    time.sleep(backoff)
                    attempt += 1
                    continue
                raise

    def summarize_batch(self, items: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
        """批量合并解读多条热点信息，降低请求频率避免触发限流。"""
        if not items:
            return {}
        if len(items) == 1:
            one = items[0]
            return {one["id"]: self.summarize_item(one)}

        if not self.providers:
            return {
                item["id"]: self.fallback_summary(item, reason="未配置任何大模型 API Key")
                for item in items
            }

        sections = []
        item_map: dict[str, dict[str, Any]] = {}
        for idx, item in enumerate(items, start=1):
            iid = str(item["id"]).strip()
            item_map[iid.lower()] = item
            sections.append(f"=== 热点 {idx} ===\n{self._build_user_prompt(item)}")
        batch_prompt = "\n\n".join(sections)

        results: dict[str, dict[str, Any]] = {}
        for provider in self.providers:
            if self._is_tripped(provider.name):
                continue
            try:
                raw_text = self._call_with_retry(provider, batch_prompt, system_prompt=BATCH_HOT_PROMPT)
                parsed = _extract_json_object(raw_text)
                parsed_items = parsed.get("items")
                if not isinstance(parsed_items, list):
                    raise ValueError("批量响应中缺少 items 数组")

                for entry in parsed_items:
                    if not isinstance(entry, dict):
                        continue
                    eid = str(entry.get("id") or "").strip().lower()
                    if eid in item_map:
                        orig = item_map[eid]
                        norm = _normalize_hot_summary(entry, orig)
                        norm["provider"] = provider.name
                        norm["model"] = provider.model
                        norm["ai_generated"] = True
                        results[orig["id"]] = norm

                if results:
                    self._record_success(provider.name)
                    break
                raise ValueError("批量响应未能匹配任何热点 id")
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "模型通道 %s 批量解读 %d 条热点失败，尝试切换或降级: %s",
                    provider.name,
                    len(items),
                    exc,
                )
                self._record_failure(provider.name)

        for item in items:
            if item["id"] not in results:
                results[item["id"]] = self.summarize_item(item)

        return results

    def summarize_item(self, item: dict[str, Any]) -> dict[str, Any]:
        """单条热点解读，失败时按优先级自动切换模型通道，全挂优雅降级。"""
        if not self.providers:
            return self.fallback_summary(item, reason="未配置任何大模型 API Key")

        user_prompt = self._build_user_prompt(item)
        last_error = ""

        for provider in self.providers:
            if self._is_tripped(provider.name):
                continue
            try:
                raw_text = self._call_with_retry(provider, user_prompt, system_prompt=SINGLE_HOT_PROMPT)
                parsed = _extract_json_object(raw_text)
                normalized = _normalize_hot_summary(parsed, item)
                normalized["provider"] = provider.name
                normalized["model"] = provider.model
                normalized["ai_generated"] = True
                self._record_success(provider.name)
                return normalized
            except Exception as exc:  # noqa: BLE001
                last_error = f"[{provider.name}] {exc}"
                logger.warning(
                    "模型通道 %s 解读 %s 失败，自动切换下一个: %s",
                    provider.name,
                    item.get("id"),
                    exc,
                )
                self._record_failure(provider.name)

        return self.fallback_summary(item, reason=last_error or "所有模型通道均不可用")

    @staticmethod
    def fallback_summary(item: dict[str, Any], reason: str = "") -> dict[str, Any]:
        title = str(item.get("topic") or item.get("title") or "暂无标题").strip()
        desc = str(item.get("why_spiking") or item.get("description") or title).strip()
        comment = str(item.get("top_comment") or "").strip()
        platform = str(item.get("platform") or "").strip()
        if platform in ("V2EX", "掘金"):
            category = "AI与科技"
        elif platform == "百度热搜":
            category = "社会民生"
        else:
            category = "综合热点"

        return {
            "title_zh": title,
            "category": category,
            "one_liner": desc[:80] if desc else title,
            "why_hot": desc or "暂未生成 AI 中文解读，建议点击原文链接查看详情。",
            "top_comment_zh": comment,
            "tags": [platform] if platform else [],
            "provider": "fallback",
            "model": "",
            "ai_generated": False,
            "fallback_reason": reason,
        }

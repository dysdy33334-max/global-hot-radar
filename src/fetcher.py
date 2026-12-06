from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import requests

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/124.0.0.0 Safari/537.36"
)


def _make_id(prefix: str, seed: str) -> str:
    digest = hashlib.sha1(seed.strip().lower().encode("utf-8")).hexdigest()[:12]
    return f"{prefix}-{digest}"


def _extract_json_from_stdout(stdout: str) -> dict[str, Any]:
    """从命令行标准输出中稳健提取 JSON 对象（跳过前后可能出现的日志/横幅文本）。"""
    text = (stdout or "").strip()
    if not text:
        raise ValueError("stdout 为空")
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end <= start:
        raise ValueError(f"未在输出中找到 JSON 对象: {text[:200]}")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("解析结果不是 JSON 对象")
    return data


def _format_top_comment(raw_comment: Any) -> str:
    if not raw_comment:
        return ""
    if isinstance(raw_comment, str):
        return " ".join(raw_comment.split())
    if isinstance(raw_comment, dict):
        text = str(
            raw_comment.get("text")
            or raw_comment.get("body")
            or raw_comment.get("comment")
            or ""
        ).strip()
        author = str(raw_comment.get("author") or raw_comment.get("user") or "").strip()
        source = str(raw_comment.get("source") or "").strip()
        prefix_parts = [p for p in (source, author) if p]
        prefix = f"[{' · '.join(prefix_parts)}] " if prefix_parts else ""
        return " ".join(f"{prefix}{text}".split()) if text else ""
    return " ".join(str(raw_comment).split())


def _normalize_urls(raw_urls: Any) -> list[str]:
    if not isinstance(raw_urls, list):
        return []
    urls: list[str] = []
    for item in raw_urls:
        if isinstance(item, str) and item.startswith("http"):
            urls.append(item)
        elif isinstance(item, dict):
            u = str(item.get("url") or item.get("link") or "").strip()
            if u.startswith("http"):
                urls.append(u)
    return urls


def find_last30days_script(project_root: Path | None = None) -> Path | None:
    """按优先级定位 mvanhorn/last30days-skill 核心脚本 last30days.py。"""
    root = project_root or PROJECT_ROOT
    candidates: list[Path] = []
    env_dir = os.getenv("LAST30DAYS_REPO_DIR", "").strip()
    if env_dir:
        candidates.append(Path(env_dir))
    candidates.append(root / "_vendor" / "last30days-skill")
    candidates.append(Path(r"E:\项目部署\last30days-skill"))

    for base in candidates:
        script = base / "skills" / "last30days" / "scripts" / "last30days.py"
        if script.is_file():
            return script
    return None


def _run_last30days_discover(
    script_path: Path,
    shallow: bool = False,
    timeout: int = 240,
) -> dict[str, Any]:
    cmd = [
        sys.executable,
        str(script_path),
        "--discover",
        "--emit=json",
        "--no-browser-cookies",
    ]
    if shallow:
        cmd.append("--discover-shallow")
    else:
        cmd.append("--quick")

    env = os.environ.copy()
    env.update(
        {
            "LAST30DAYS_ALLOW_ENGINE_PLAN": "1",
            "LAST30DAYS_REASONING_PROVIDER": "local",
            "LAST30DAYS_SCHEDULED_RUN": "1",
            "LAST30DAYS_MEMORY_DIR": "",
            "PYTHONIOENCODING": "utf-8",
        }
    )

    proc = subprocess.run(
        cmd,
        cwd=str(script_path.parent),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    if proc.returncode != 0:
        err_preview = (proc.stderr or proc.stdout or "").strip()[:300]
        raise RuntimeError(f"last30days 退出码 {proc.returncode}: {err_preview}")
    return _extract_json_from_stdout(proc.stdout)


def _normalize_last30days_results(
    payload: dict[str, Any],
    origin: str,
    limit: int,
) -> list[dict[str, Any]]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return []

    items: list[dict[str, Any]] = []
    for idx, entry in enumerate(raw_results[:limit], start=1):
        if not isinstance(entry, dict):
            continue
        topic = str(entry.get("topic") or "").strip()
        if not topic:
            continue
        evidence_urls = _normalize_urls(entry.get("evidence_urls"))
        fallback_url = f"https://www.google.com/search?q={requests.utils.quote(topic)}"
        sources = [str(s).strip() for s in (entry.get("sources") or []) if str(s).strip()]

        items.append(
            {
                "id": _make_id("global", topic),
                "rank": int(entry.get("rank") or idx),
                "section": "global",
                "topic": topic,
                "why_spiking": str(entry.get("why_spiking") or "").strip(),
                "momentum": str(entry.get("momentum") or "building").strip(),
                "velocity_score": entry.get("velocity_score") or 0,
                "sources": sources,
                "corroboration_count": int(entry.get("corroboration_count") or len(sources) or 1),
                "engagement": entry.get("engagement") if isinstance(entry.get("engagement"), dict) else {},
                "top_comment": _format_top_comment(entry.get("top_comment")),
                "evidence_urls": evidence_urls,
                "url": evidence_urls[0] if evidence_urls else fallback_url,
                "origin": origin,
            }
        )
    return items


def fetch_hackernews_fallback(limit: int = 10, timeout: int = 15) -> list[dict[str, Any]]:
    """当 last30days 本地不可用或无有效结果时，兜底抓取 Hacker News 热门话题。"""
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})

    try:
        resp = session.get("https://hacker-news.firebaseio.com/v0/topstories.json", timeout=timeout)
        resp.raise_for_status()
        story_ids = resp.json()[: max(limit * 2, 15)]
    except (requests.RequestException, ValueError) as exc:
        logger.warning("Hacker News 兜底抓取失败: %s", exc)
        return []

    items: list[dict[str, Any]] = []
    for sid in story_ids:
        if len(items) >= limit:
            break
        try:
            item_resp = session.get(
                f"https://hacker-news.firebaseio.com/v0/item/{sid}.json",
                timeout=timeout,
            )
            item_resp.raise_for_status()
            story = item_resp.json()
            if not isinstance(story, dict) or story.get("type") != "story":
                continue
            title = str(story.get("title") or "").strip()
            if not title:
                continue
            hn_url = f"https://news.ycombinator.com/item?id={sid}"
            article_url = str(story.get("url") or "").strip() or hn_url
            score = int(story.get("score") or 0)
            comments = int(story.get("descendants") or 0)

            items.append(
                {
                    "id": _make_id("hn", f"{sid}:{title}"),
                    "rank": len(items) + 1,
                    "section": "global",
                    "topic": title,
                    "why_spiking": f"Hacker News 热门讨论（{score} 赞 / {comments} 条评论）",
                    "momentum": "new-this-week" if score >= 150 else "building",
                    "velocity_score": score,
                    "sources": ["hackernews"],
                    "corroboration_count": 1,
                    "engagement": {"hn_score": score, "hn_comments": comments},
                    "top_comment": "",
                    "evidence_urls": [article_url] if article_url == hn_url else [article_url, hn_url],
                    "url": article_url,
                    "origin": "hackernews_fallback",
                }
            )
        except (requests.RequestException, ValueError):
            continue

    logger.info("Hacker News 兜底抓取成功: %d 条", len(items))
    return items


def fetch_global_hot_topics(
    cfg: dict[str, Any],
    project_root: Path | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """抓取全球全领域爆发热点：优先 last30days，失败/空结果自动回退 shallow，再回退 HN。"""
    fetch_cfg = cfg.get("fetch") or {}
    limit = int(fetch_cfg.get("global_limit", 10))
    discover_timeout = int(fetch_cfg.get("discover_timeout", 240))
    shallow_timeout = int(fetch_cfg.get("shallow_timeout", 90))
    http_timeout = int(fetch_cfg.get("http_timeout", 15))

    meta: dict[str, Any] = {"engine": "none", "warnings": [], "source_status": {}}
    script_path = find_last30days_script(project_root=project_root)

    if script_path is not None:
        logger.info("检测到 last30days 引擎: %s", script_path)
        for shallow, t_out, origin_name in (
            (False, discover_timeout, "last30days"),
            (True, shallow_timeout, "last30days_shallow"),
        ):
            try:
                payload = _run_last30days_discover(script_path, shallow=shallow, timeout=t_out)
                outcome = str(payload.get("outcome") or "").strip().lower()
                items = _normalize_last30days_results(payload, origin=origin_name, limit=limit)
                if outcome == "ok" and items:
                    meta["engine"] = origin_name
                    meta["warnings"] = list(payload.get("warnings") or [])
                    meta["source_status"] = dict(payload.get("source_status") or {})
                    logger.info("全球热点 [%s] 抓取成功: %d 条", origin_name, len(items))
                    return items, meta
                logger.warning(
                    "全球热点 [%s] 返回空或 outcome=%s，准备自动降级",
                    origin_name,
                    outcome or "unknown",
                )
            except Exception as exc:  # noqa: BLE001
                logger.warning("全球热点 [%s] 执行失败，准备自动降级: %s", origin_name, exc)
    else:
        logger.info("未找到本地 last30days-skill 目录，直接使用 Hacker News 兜底")

    hn_items = fetch_hackernews_fallback(limit=limit, timeout=http_timeout)
    meta["engine"] = "hackernews_fallback" if hn_items else "empty"
    return hn_items, meta


def _format_baidu_heat(raw_score: Any) -> str:
    cleaned = re.sub(r"[^\d]", "", str(raw_score or ""))
    if not cleaned:
        return "实时热搜"
    num = int(cleaned)
    if num >= 10000:
        return f"热度 {num // 10000}万"
    return f"热度 {num}"


def fetch_baidu_hot(limit: int = 6, timeout: int = 15) -> list[dict[str, Any]]:
    url = "https://top.baidu.com/api/board?platform=pc&tab=realtime"
    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        payload = resp.json()
        raw_items = payload["data"]["cards"][0]["content"]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
        logger.warning("百度热搜抓取失败: %s", exc)
        return []

    items: list[dict[str, Any]] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        if entry.get("isTop"):
            continue
        word = str(entry.get("word") or entry.get("query") or "").strip()
        desc = " ".join(str(entry.get("desc") or "").split())
        if not word or not desc:
            continue
        link = str(entry.get("url") or entry.get("rawUrl") or "").strip()
        if not link.startswith("http"):
            link = f"https://www.baidu.com/s?wd={requests.utils.quote(word)}"

        items.append(
            {
                "id": _make_id("baidu", word),
                "platform": "百度热搜",
                "section": "cn",
                "title": word,
                "description": desc,
                "heat_label": _format_baidu_heat(entry.get("hotScore")),
                "url": link,
            }
        )
        if len(items) >= limit:
            break

    logger.info("百度热搜抓取成功: %d 条", len(items))
    return items


def fetch_v2ex_hot(limit: int = 4, timeout: int = 15) -> list[dict[str, Any]]:
    url = "https://www.v2ex.com/api/topics/hot.json"
    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        raw_items = resp.json()
        if not isinstance(raw_items, list):
            return []
    except (requests.RequestException, ValueError) as exc:
        logger.warning("V2EX 热议抓取失败（国内网络超时属正常现象，云端会自动成功）: %s", exc)
        return []

    items: list[dict[str, Any]] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or "").strip()
        if not title:
            continue
        content = " ".join(str(entry.get("content") or "").split())[:400]
        node_title = str((entry.get("node") or {}).get("title") or "").strip()
        replies = int(entry.get("replies") or 0)
        topic_url = str(entry.get("url") or f"https://www.v2ex.com/t/{entry.get('id')}").strip()
        desc_parts = [f"节点: {node_title}" if node_title else "", content]
        desc = "｜".join(p for p in desc_parts if p)

        items.append(
            {
                "id": _make_id("v2ex", f"{entry.get('id')}:{title}"),
                "platform": "V2EX",
                "section": "cn",
                "title": title,
                "description": desc,
                "heat_label": f"{replies} 条回复",
                "url": topic_url,
            }
        )
        if len(items) >= limit:
            break

    logger.info("V2EX 热议抓取成功: %d 条", len(items))
    return items


def fetch_juejin_hot(limit: int = 4, timeout: int = 15) -> list[dict[str, Any]]:
    url = "https://api.juejin.cn/content_api/v1/content/article_rank?category_id=1&type=hot"
    try:
        resp = requests.get(url, timeout=timeout, headers={"User-Agent": USER_AGENT})
        resp.raise_for_status()
        payload = resp.json()
        raw_items = payload.get("data") or []
    except (requests.RequestException, ValueError, TypeError) as exc:
        logger.warning("掘金热门抓取失败: %s", exc)
        return []

    items: list[dict[str, Any]] = []
    for entry in raw_items:
        if not isinstance(entry, dict):
            continue
        content = entry.get("content") or {}
        counter = entry.get("content_counter") or {}
        author = entry.get("author") or {}
        cid = str(content.get("content_id") or "").strip()
        title = str(content.get("title") or "").strip()
        if not cid or not title:
            continue
        brief = " ".join(str(content.get("brief") or "").split())
        author_name = str(author.get("name") or "").strip()
        view = int(counter.get("view") or 0)
        hot_rank = int(counter.get("hot_rank") or 0)
        heat_label = f"热度值 {hot_rank}" if hot_rank > 0 else f"{view} 阅读"
        desc = brief or (f"作者: {author_name}（{view} 阅读）" if author_name else f"{view} 阅读")

        items.append(
            {
                "id": _make_id("juejin", cid),
                "platform": "掘金",
                "section": "cn",
                "title": title,
                "description": desc,
                "heat_label": heat_label,
                "url": f"https://juejin.cn/post/{cid}",
            }
        )
        if len(items) >= limit:
            break

    logger.info("掘金热门抓取成功: %d 条", len(items))
    return items


def fetch_cn_hot_topics(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """抓取百度热搜、V2EX、掘金并交错合并，兼顾社会热议与技术讨论。"""
    fetch_cfg = cfg.get("fetch") or {}
    if not bool(fetch_cfg.get("enable_cn_hot", True)):
        return []

    timeout = int(fetch_cfg.get("http_timeout", 15))
    cn_limit = int(fetch_cfg.get("cn_limit", 12))
    baidu = fetch_baidu_hot(limit=int(fetch_cfg.get("baidu_limit", 6)), timeout=timeout)
    v2ex = fetch_v2ex_hot(limit=int(fetch_cfg.get("v2ex_limit", 4)), timeout=timeout)
    juejin = fetch_juejin_hot(limit=int(fetch_cfg.get("juejin_limit", 4)), timeout=timeout)

    merged: list[dict[str, Any]] = []
    buckets = [baidu, v2ex, juejin]
    max_len = max((len(b) for b in buckets), default=0)
    for i in range(max_len):
        for bucket in buckets:
            if i < len(bucket):
                merged.append(bucket[i])
                if len(merged) >= cn_limit:
                    break
        if len(merged) >= cn_limit:
            break

    for rank, item in enumerate(merged, start=1):
        item["rank"] = rank
    return merged

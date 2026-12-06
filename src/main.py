from __future__ import annotations

import argparse
import logging
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.fetcher import fetch_cn_hot_topics, fetch_global_hot_topics
from src.llm_router import MultiModelRouter, load_providers
from src.notifier import MultiChannelNotifier, build_hot_email_html, build_hot_markdown
from src.storage import HotRadarStorage

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
logger = logging.getLogger("hot-radar")

BJT = timezone(timedelta(hours=8))


def load_config(config_path: Path) -> dict[str, Any]:
    if not config_path.exists():
        raise FileNotFoundError(f"找不到配置文件: {config_path}")
    return yaml.safe_load(config_path.read_text(encoding="utf-8")) or {}


def run_radar(
    config_path: Path,
    dry_run: bool = False,
    no_llm: bool = False,
    force: bool = False,
) -> dict[str, Any]:
    load_dotenv(PROJECT_ROOT / ".env")
    cfg = load_config(config_path)

    fetch_cfg = cfg.get("fetch") or {}
    cache_cfg = cfg.get("cache") or {}
    llm_cfg = cfg.get("llm") or {}
    notify_cfg = cfg.get("notify") or {}
    site_cfg = cfg.get("site") or {}

    now_bjt = datetime.now(BJT)
    date_str = now_bjt.strftime("%Y-%m-%d")

    storage = HotRadarStorage(
        data_dir=PROJECT_ROOT / "docs" / "data",
        ttl_days=int(cache_cfg.get("ttl_days", 3)),
        history_keep_days=int(cache_cfg.get("history_keep_days", 90)),
    )

    today_history = storage.history_dir / f"{date_str}.json"
    if not force and not dry_run and today_history.exists():
        logger.info("今日（%s）热点日报已生成并推送过，跳过重复执行（如需强制重跑请加 --force）", date_str)
        return {}

    logger.info("=== 开始抓取全网全领域热点（%s）===", date_str)
    global_items, global_meta = fetch_global_hot_topics(cfg, project_root=PROJECT_ROOT)
    cn_items = fetch_cn_hot_topics(cfg)

    all_items = global_items + cn_items
    cache = storage.load_cache()

    llm_enabled = bool(llm_cfg.get("enabled", True)) and not no_llm
    providers = load_providers(llm_cfg) if llm_enabled else []
    router = MultiModelRouter(
        providers=providers,
        timeout=int(llm_cfg.get("timeout", 75)),
        circuit_breaker_failures=int(llm_cfg.get("circuit_breaker_failures", 3)),
        request_interval_seconds=float(llm_cfg.get("request_interval_seconds", 6.5)),
        rate_limit_retries=int(llm_cfg.get("rate_limit_retries", 2)),
    )

    if llm_enabled and router.has_providers:
        provider_names = " -> ".join(f"{p.name}({p.model})" for p in providers)
        logger.info("已启用多模型路由: %s", provider_names)
    elif llm_enabled:
        logger.warning("未检测到任何可用的大模型 API Key，将自动降级为原始标题与简介")
    else:
        logger.info("已禁用大模型解读（--no-llm 或 config.llm.enabled=false）")

    summaries: dict[str, dict[str, Any]] = {}
    to_summarize: list[dict[str, Any]] = []
    for item in all_items:
        iid = item["id"]
        if iid in cache:
            summaries[iid] = cache[iid]
        else:
            to_summarize.append(item)

    max_per_run = int(llm_cfg.get("max_summarize_per_run", 30))
    if llm_enabled and router.has_providers and to_summarize:
        batch = to_summarize[:max_per_run]
        batch_size = max(1, int(llm_cfg.get("batch_size", 5)))
        total_batches = (len(batch) + batch_size - 1) // batch_size
        logger.info("待解读新热点 %d 条（本次处理上限 %d，每批 %d 条）", len(to_summarize), len(batch), batch_size)

        for b_idx in range(0, len(batch), batch_size):
            chunk = batch[b_idx : b_idx + batch_size]
            logger.info("正在调用 AI 批量解读第 %d/%d 批（%d 条热点）...", b_idx // batch_size + 1, total_batches, len(chunk))
            batch_results = router.summarize_batch(chunk)
            now_iso = datetime.now(timezone.utc).isoformat()
            for iid, summary in batch_results.items():
                summary["updated_at"] = now_iso
                summaries[iid] = summary
                if summary.get("ai_generated"):
                    cache[iid] = summary

        storage.save_cache(cache)

    for item in all_items:
        item["summary"] = summaries.get(
            item["id"],
            MultiModelRouter.fallback_summary(item, reason="未触发 AI 解读"),
        )

    active_providers_used = sorted(
        {
            s.get("provider")
            for s in summaries.values()
            if s.get("ai_generated") and s.get("provider")
        }
    )

    report = {
        "date": date_str,
        "generated_at": now_bjt.isoformat(),
        "site": {
            "title": site_cfg.get("title", "全网热点情报雷达"),
            "subtitle": site_cfg.get("subtitle", ""),
        },
        "meta": {
            "global_count": len(global_items),
            "cn_count": len(cn_items),
            "global_engine": global_meta.get("engine", "none"),
            "ai_providers_used": active_providers_used,
        },
        "sections": {
            "global": global_items,
            "cn": cn_items,
        },
    }

    storage.save_report(date_str, report)
    logger.info("数据已归档至 docs/data/latest.json 与 docs/data/history/%s.json", date_str)

    site_url = os.getenv("SITE_URL", "").strip() or str(site_cfg.get("url") or "").strip()
    global_top_n = int(notify_cfg.get("global_top_n", 8))
    cn_top_n = int(notify_cfg.get("cn_top_n", 8))

    title, markdown_body = build_hot_markdown(
        report,
        site_url=site_url,
        global_top_n=global_top_n,
        cn_top_n=cn_top_n,
    )
    html_body = build_hot_email_html(
        report,
        site_url=site_url,
        global_top_n=global_top_n,
        cn_top_n=cn_top_n,
    )

    if dry_run:
        logger.info("--dry-run 模式：跳过推送。以下为推送预览前 500 字：\n%s", markdown_body[:500])
    else:
        notifier = MultiChannelNotifier(timeout=int(fetch_cfg.get("http_timeout", 20)))
        notifier.send(title, markdown_body, html_content=html_body)

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="全网热点情报雷达")
    parser.add_argument("--config", type=str, default=str(PROJECT_ROOT / "config.yaml"), help="配置文件路径")
    parser.add_argument("--dry-run", action="store_true", help="仅抓取并生成网页数据，不发送推送")
    parser.add_argument("--no-llm", action="store_true", help="跳过大模型调用（快速测试抓取和 UI）")
    parser.add_argument("--force", action="store_true", help="强制重新执行并推送（即使今天已推送过）")
    args = parser.parse_args()

    run_radar(Path(args.config), dry_run=args.dry_run, no_llm=args.no_llm, force=args.force)


if __name__ == "__main__":
    main()

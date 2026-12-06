from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src import main as radar_main
from src.fetcher import (
    fetch_baidu_hot,
    fetch_cn_hot_topics,
    fetch_global_hot_topics,
    fetch_juejin_hot,
    fetch_v2ex_hot,
)
from src.llm_router import MultiModelRouter, ProviderConfig
from src.notifier import MultiChannelNotifier, build_hot_email_html, build_hot_markdown
from src.storage import HotRadarStorage


class TestFetcher(unittest.TestCase):
    def test_last30days_discovery_parse_and_shallow_fallback(self) -> None:
        fake_script = PROJECT_ROOT / "_fake_last30days.py"
        shallow_json = {
            "schema_version": "1.1",
            "kind": "discovery",
            "outcome": "ok",
            "results": [
                {
                    "rank": 1,
                    "topic": "OpenClaw agent explosion",
                    "why_spiking": "Massive viral discussions across Reddit and HN.",
                    "momentum": "new-this-week",
                    "velocity_score": 96.5,
                    "sources": ["reddit", "hackernews", "github"],
                    "corroboration_count": 3,
                    "engagement": {"reddit_upvotes": 1400},
                    "top_comment": "This actually works locally without cloud lock-in.",
                    "evidence_urls": ["https://news.ycombinator.com/item?id=1"],
                }
            ],
            "warnings": [],
            "source_status": {"reddit": "ok", "hackernews": "ok"},
        }

        nothing_solid_proc = MagicMock(
            returncode=0,
            stdout=json.dumps({"schema_version": "1.1", "outcome": "nothing-solid", "results": []}),
            stderr="",
        )
        shallow_proc = MagicMock(
            returncode=0,
            stdout="Banner line\n" + json.dumps(shallow_json),
            stderr="",
        )

        with (
            patch("src.fetcher.find_last30days_script", return_value=fake_script),
            patch("src.fetcher.subprocess.run", side_effect=[nothing_solid_proc, shallow_proc]) as mock_run,
        ):
            items, meta = fetch_global_hot_topics({"fetch": {"global_limit": 5}})

        self.assertEqual(mock_run.call_count, 2)
        self.assertEqual(meta["engine"], "last30days_shallow")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["topic"], "OpenClaw agent explosion")
        self.assertEqual(items[0]["corroboration_count"], 3)
        self.assertIn("works locally", items[0]["top_comment"])

    def test_global_falls_back_to_hackernews_when_last30days_fails(self) -> None:
        hn_sample = [
            {
                "id": "hn-1",
                "rank": 1,
                "section": "global",
                "topic": "Show HN: Local search engine",
                "why_spiking": "Hacker News 热门讨论（220 赞 / 40 条评论）",
                "momentum": "new-this-week",
                "velocity_score": 220,
                "sources": ["hackernews"],
                "corroboration_count": 1,
                "engagement": {"hn_score": 220, "hn_comments": 40},
                "top_comment": "",
                "evidence_urls": ["https://news.ycombinator.com/item?id=1"],
                "url": "https://news.ycombinator.com/item?id=1",
                "origin": "hackernews_fallback",
            }
        ]
        with (
            patch("src.fetcher.find_last30days_script", return_value=None),
            patch("src.fetcher.fetch_hackernews_fallback", return_value=hn_sample),
        ):
            items, meta = fetch_global_hot_topics({"fetch": {"global_limit": 5}})

        self.assertEqual(meta["engine"], "hackernews_fallback")
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["origin"], "hackernews_fallback")

    def test_cn_hot_sources_and_v2ex_timeout_resilience(self) -> None:
        baidu_payload = {
            "data": {
                "cards": [
                    {
                        "content": [
                            {"word": "置顶话题", "desc": "置顶", "isTop": True, "hotScore": "9999999"},
                            {
                                "word": "国产开源新突破",
                                "desc": "开发者社区广泛关注新版本发布。",
                                "hotScore": "7713260",
                                "url": "https://www.baidu.com/s?wd=test",
                                "isTop": False,
                            },
                        ]
                    }
                ]
            }
        }
        juejin_payload = {
            "data": [
                {
                    "content": {"content_id": "7715284568966037554", "title": "一线大厂的Git规范", "brief": ""},
                    "content_counter": {"view": 569, "hot_rank": 414},
                    "author": {"name": "技术博主"},
                }
            ]
        }

        def fake_get(url: str, **kwargs):
            if "top.baidu.com" in url:
                m = MagicMock()
                m.raise_for_status.return_value = None
                m.json.return_value = baidu_payload
                return m
            if "v2ex.com" in url:
                raise requests.ConnectTimeout("timed out")
            if "juejin.cn" in url:
                m = MagicMock()
                m.raise_for_status.return_value = None
                m.json.return_value = juejin_payload
                return m
            raise AssertionError(f"Unexpected URL: {url}")

        with patch("src.fetcher.requests.get", side_effect=fake_get):
            baidu = fetch_baidu_hot(limit=6)
            v2ex = fetch_v2ex_hot(limit=4)
            juejin = fetch_juejin_hot(limit=4)
            merged = fetch_cn_hot_topics({"fetch": {"enable_cn_hot": True, "cn_limit": 12}})

        self.assertEqual(len(baidu), 1)
        self.assertEqual(baidu[0]["heat_label"], "热度 771万")
        self.assertEqual(v2ex, [])
        self.assertEqual(len(juejin), 1)
        self.assertEqual(juejin[0]["heat_label"], "热度值 414")
        self.assertEqual(len(merged), 2)
        self.assertEqual([m["platform"] for m in merged], ["百度热搜", "掘金"])


class TestLLMRouterAndNotifier(unittest.TestCase):
    def test_batch_summarization_with_provider_fallback(self) -> None:
        providers = [
            ProviderConfig("DownRelay", "openai_compatible", "https://down.local/v1", "sk-1", "m1"),
            ProviderConfig("AgnesBackup", "openai_compatible", "https://agnes.local/v1", "sk-2", "agnes-3.0-flash"),
        ]
        router = MultiModelRouter(providers, timeout=5, circuit_breaker_failures=2)

        items = [
            {
                "id": "global-aaa",
                "section": "global",
                "topic": "AI browser agents",
                "why_spiking": "Trending across Reddit",
                "sources": ["reddit", "hn"],
                "top_comment": "Works great.",
            },
            {
                "id": "baidu-bbb",
                "section": "cn",
                "platform": "百度热搜",
                "title": "北京初雪",
                "heat_label": "热度 600万",
                "description": "多区迎来降雪",
            },
        ]

        ok_resp = MagicMock()
        ok_resp.raise_for_status.return_value = None
        ok_resp.json.return_value = {
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "items": [
                                    {
                                        "id": "global-aaa",
                                        "title_zh": "AI 浏览器智能体爆发",
                                        "category": "AI与科技",
                                        "one_liner": "新一代浏览器自动化智能体在海外社区刷屏",
                                        "why_hot": "开源替代方案上线，实测准确率大幅提高。",
                                        "top_comment_zh": "本地运行效果很稳。",
                                        "tags": ["AI智能体", "浏览器自动化"],
                                    },
                                    {
                                        "id": "baidu-bbb",
                                        "title_zh": "北京迎来降雪天气",
                                        "category": "社会民生",
                                        "one_liner": "北京多区出现今冬初雪引发网友关注",
                                        "why_hot": "冷空气南下带来大范围降雪，市民纷纷打卡分享。",
                                        "top_comment_zh": "",
                                        "tags": ["天气", "北京"],
                                    },
                                ]
                            },
                            ensure_ascii=False,
                        )
                    }
                }
            ]
        }

        def fake_post(url: str, **kwargs):
            if "down.local" in url:
                raise RuntimeError("502 Bad Gateway")
            return ok_resp

        with patch("src.llm_router.requests.post", side_effect=fake_post):
            res = router.summarize_batch(items)

        self.assertTrue(res["global-aaa"]["ai_generated"])
        self.assertEqual(res["global-aaa"]["provider"], "AgnesBackup")
        self.assertEqual(res["global-aaa"]["category"], "AI与科技")
        self.assertEqual(res["baidu-bbb"]["title_zh"], "北京迎来降雪天气")

    def test_email_html_and_daily_idempotency(self) -> None:
        report = {
            "date": "2026-12-06",
            "sections": {
                "global": [
                    {
                        "id": "g1",
                        "rank": 1,
                        "topic": "Sample Topic",
                        "momentum": "new-this-week",
                        "sources": ["reddit", "hackernews"],
                        "corroboration_count": 2,
                        "evidence_urls": ["https://example.com/1"],
                        "url": "https://example.com/1",
                        "summary": {
                            "title_zh": "全网测试热点",
                            "category": "AI与科技",
                            "one_liner": "这是一个测试爆发热点",
                            "why_hot": "多平台同时热议。",
                            "top_comment_zh": "网友神评很赞。",
                        },
                    }
                ],
                "cn": [
                    {
                        "id": "c1",
                        "rank": 1,
                        "platform": "百度热搜",
                        "title": "中文热议测试",
                        "heat_label": "热度 500万",
                        "url": "https://www.baidu.com",
                        "summary": {
                            "title_zh": "中文热议测试",
                            "category": "社会民生",
                            "one_liner": "国内社区正在热议的话题",
                            "why_hot": "讨论度持续上升。",
                        },
                    }
                ],
            },
        }
        title, md = build_hot_markdown(report, site_url="https://demo.github.io/global-hot-radar/")
        self.assertIn("2026-12-06", title)
        self.assertIn("全网测试热点", md)
        self.assertIn("中文热议测试", md)

        html_doc = build_hot_email_html(report, site_url="https://demo.github.io/global-hot-radar/")
        self.assertIn("<!DOCTYPE html>", html_doc)
        self.assertIn("全网测试热点", html_doc)
        self.assertIn("网友高赞原话", html_doc)
        self.assertIn("中文社区今日热议", html_doc)

        # Idempotency check: if today's history file exists and force=False, skip execution
        with tempfile.TemporaryDirectory() as tmp:
            tmp_root = Path(tmp)
            cfg_path = tmp_root / "config.yaml"
            cfg_path.write_text("site:\n  title: Test\n", encoding="utf-8")
            storage = HotRadarStorage(tmp_root / "docs" / "data")
            date_str = radar_main.datetime.now(radar_main.BJT).strftime("%Y-%m-%d")
            storage.save_report(date_str, report)

            with (
                patch.object(radar_main, "PROJECT_ROOT", tmp_root),
                patch("src.main.fetch_global_hot_topics") as mock_global,
            ):
                out = radar_main.run_radar(cfg_path, dry_run=False, force=False)
                self.assertEqual(out, {})
                mock_global.assert_not_called()

        # Email notifier check
        mock_smtp = MagicMock()
        env = {"SMTP_USER": "demo@qq.com", "SMTP_PASSWORD": "code", "PUSHPLUS_TOKEN": "", "SERVERCHAN_SENDKEY": ""}
        with patch.dict(os.environ, env, clear=False), patch("src.notifier.smtplib.SMTP_SSL") as smtp_cls:
            smtp_cls.return_value.__enter__.return_value = mock_smtp
            res = MultiChannelNotifier().send(title, md, html_content=html_doc)
        self.assertEqual(res, {"email": True})


if __name__ == "__main__":
    unittest.main()

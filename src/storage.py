from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class HotRadarStorage:
    """管理全网热点 AI 解读缓存与每日榜单 JSON 归档（供静态 Web UI 读取）。"""

    def __init__(self, data_dir: Path, ttl_days: int = 3, history_keep_days: int = 90) -> None:
        self.data_dir = data_dir
        self.history_dir = data_dir / "history"
        self.cache_path = data_dir / "topic_cache.json"
        self.latest_path = data_dir / "latest.json"
        self.dates_path = data_dir / "dates.json"
        self.ttl_days = max(1, ttl_days)
        self.history_keep_days = max(7, history_keep_days)

        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.history_dir.mkdir(parents=True, exist_ok=True)

    def load_cache(self) -> dict[str, dict[str, Any]]:
        if not self.cache_path.exists():
            return {}
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                return {}
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("读取缓存失败，将使用空缓存: %s", exc)
            return {}

        cutoff = datetime.now(timezone.utc) - timedelta(days=self.ttl_days)
        valid: dict[str, dict[str, Any]] = {}
        for key, entry in raw.items():
            if not isinstance(entry, dict) or not entry.get("ai_generated"):
                continue
            updated_str = str(entry.get("updated_at") or "")
            try:
                updated_dt = datetime.fromisoformat(updated_str.replace("Z", "+00:00"))
                if updated_dt.tzinfo is None:
                    updated_dt = updated_dt.replace(tzinfo=timezone.utc)
                if updated_dt >= cutoff:
                    valid[key] = entry
            except ValueError:
                continue
        return valid

    def save_cache(self, cache: dict[str, dict[str, Any]]) -> None:
        self.cache_path.write_text(
            json.dumps(cache, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def save_report(self, date_str: str, report: dict[str, Any]) -> None:
        encoded = json.dumps(report, ensure_ascii=False, indent=2)
        self.latest_path.write_text(encoded, encoding="utf-8")
        (self.history_dir / f"{date_str}.json").write_text(encoded, encoding="utf-8")
        self._update_dates_index()

    def _update_dates_index(self) -> None:
        files = sorted(self.history_dir.glob("*.json"), reverse=True)
        keep_files = files[: self.history_keep_days]
        for old_file in files[self.history_keep_days :]:
            try:
                old_file.unlink()
            except OSError:
                pass

        dates = [f.stem for f in keep_files]
        self.dates_path.write_text(
            json.dumps({"dates": dates}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

from __future__ import annotations

import html
import logging
import os
import smtplib
from email.header import Header
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
from email.utils import formataddr
from typing import Any

import requests

logger = logging.getLogger(__name__)


def _momentum_label(momentum: str) -> str:
    m = (momentum or "").strip().lower()
    if m == "new-this-week":
        return "🔥 本周新爆"
    return "📈 持续升温"


def _format_sources(sources: list[str]) -> str:
    if not sources:
        return "全网综合"
    mapping = {
        "reddit": "Reddit",
        "hackernews": "HN",
        "polymarket": "Polymarket",
        "github": "GitHub",
        "youtube": "YouTube",
        "x": "X",
        "digg": "Digg",
        "arxiv": "arXiv",
        "techmeme": "Techmeme",
        "yahoofinance": "Yahoo财经",
        "web": "Web",
    }
    return " · ".join(mapping.get(s.lower(), s) for s in sources[:5])


def build_hot_markdown(
    report: dict[str, Any],
    site_url: str = "",
    global_top_n: int = 8,
    cn_top_n: int = 8,
) -> tuple[str, str]:
    """构建适合 PushPlus / Server酱 或纯文本邮件回退的 Markdown 日报。"""
    date_str = report.get("date", "")
    sections = report.get("sections") or {}
    global_items = sections.get("global") or []
    cn_items = sections.get("cn") or []

    title = f"全网热点情报雷达｜{date_str}"
    lines: list[str] = [
        f"## 🌍 全网热点情报雷达（{date_str}）",
        "",
        f"> 今日收录：全球全领域热点 **{len(global_items)}** 条 · 中文社区热议 **{len(cn_items)}** 条",
        "",
        "### 🔥 全球全领域爆发热点",
        "",
    ]

    if not global_items:
        lines.append("今日暂未抓取到全球热点数据。")
        lines.append("")
    else:
        for idx, item in enumerate(global_items[:global_top_n], start=1):
            s = item.get("summary") or {}
            title_zh = s.get("title_zh") or item.get("topic") or "暂无标题"
            category = s.get("category") or "综合热点"
            one_liner = s.get("one_liner") or ""
            why_hot = s.get("why_hot") or ""
            top_comment = s.get("top_comment_zh") or ""
            mom = _momentum_label(item.get("momentum", ""))
            sources_str = _format_sources(item.get("sources") or [])

            lines.append(
                f"**{idx}. [{title_zh}]({item['url']})**  \n"
                f"`{category}` · {mom} · 来源：{sources_str}"
            )
            if one_liner:
                lines.append(f"- **一句话**：{one_liner}")
            if why_hot and why_hot != one_liner:
                lines.append(f"- **爆发原因**：{why_hot}")
            if top_comment:
                lines.append(f"- **💬 网友高赞原话**：{top_comment}")
            lines.append("")

    if cn_items:
        lines.append("---")
        lines.append("### 🇨🇳 中文社区今日热议")
        lines.append("")
        for idx, item in enumerate(cn_items[:cn_top_n], start=1):
            s = item.get("summary") or {}
            title_zh = s.get("title_zh") or item.get("title") or "暂无标题"
            one_liner = s.get("one_liner") or ""
            platform = item.get("platform") or "中文社区"
            heat = item.get("heat_label") or ""
            lines.append(
                f"**{idx}. [{title_zh}]({item['url']})**（`{platform}` · {heat}）"
            )
            if one_liner:
                lines.append(f"- {one_liner}")
            lines.append("")

    if site_url:
        lines.append("---")
        lines.append(f"🌐 **[点击打开完整 Web 看板（分类筛选与历史归档）]({site_url})**")

    return title, "\n".join(lines)


def build_hot_email_html(
    report: dict[str, Any],
    site_url: str = "",
    global_top_n: int = 8,
    cn_top_n: int = 8,
) -> str:
    """构建适配个人微信「QQ邮箱提醒」与手机/电脑阅读的 HTML 图文早报。"""
    esc = html.escape
    date_str = esc(str(report.get("date", "")))
    sections = report.get("sections") or {}
    global_items = sections.get("global") or []
    cn_items = sections.get("cn") or []

    global_cards: list[str] = []
    for idx, item in enumerate(global_items[:global_top_n], start=1):
        s = item.get("summary") or {}
        title_zh = esc(str(s.get("title_zh") or item.get("topic") or "暂无标题"))
        orig_topic = str(item.get("topic") or "").strip()
        orig_html = (
            f'<div style="font-size:12px;color:#64748b;margin-top:3px;">原话题：{esc(orig_topic)}</div>'
            if orig_topic and orig_topic != s.get("title_zh")
            else ""
        )
        category = esc(str(s.get("category") or "综合热点"))
        one_liner = esc(str(s.get("one_liner") or ""))
        why_hot = esc(str(s.get("why_hot") or ""))
        if why_hot == one_liner:
            why_hot = ""
        top_comment = esc(str(s.get("top_comment_zh") or ""))

        is_new = str(item.get("momentum") or "").lower() == "new-this-week"
        mom_bg = "#fff7ed" if is_new else "#eff6ff"
        mom_color = "#c2410c" if is_new else "#1d4ed8"
        mom_text = "🔥 本周新爆" if is_new else "📈 持续升温"

        sources_list = item.get("sources") or []
        corroboration = int(item.get("corroboration_count") or len(sources_list) or 1)
        sources_text = esc(_format_sources(sources_list))

        evidence_urls = item.get("evidence_urls") or []
        links = []
        for l_idx, u in enumerate(evidence_urls[:3], start=1):
            links.append(
                f'<a href="{esc(u)}" style="color:#2563eb;text-decoration:none;margin-right:10px;">来源链接 {l_idx} →</a>'
            )
        if not links and item.get("url"):
            links.append(
                f'<a href="{esc(item["url"])}" style="color:#2563eb;text-decoration:none;">查看详情 →</a>'
            )

        comment_html = (
            f"""
            <blockquote style="margin:10px 0 0;padding:8px 12px;background:#f8fafc;border-left:3px solid #3b82f6;
                               border-radius:6px;font-size:13px;color:#334155;line-height:1.55;">
              <strong>💬 网友高赞原话：</strong>{top_comment}
            </blockquote>
            """
            if top_comment
            else ""
        )

        why_html = (
            f'<p style="margin:6px 0 0;font-size:13.5px;color:#475569;line-height:1.6;">{why_hot}</p>'
            if why_hot
            else ""
        )

        global_cards.append(
            f"""
            <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:15px 16px;margin-bottom:12px;">
              <div style="display:flex;justify-content:space-between;align-items:flex-start;flex-wrap:wrap;gap:6px;">
                <div style="font-size:15.5px;font-weight:700;line-height:1.4;">
                  <span style="color:#2563eb;margin-right:4px;">#{idx}</span>
                  <a href="{esc(item['url'])}" style="color:#0f172a;text-decoration:none;">{title_zh}</a>
                </div>
                <div style="display:flex;gap:6px;flex-wrap:wrap;">
                  <span style="background:#f1f5f9;color:#334155;font-size:11.5px;font-weight:600;padding:2px 8px;border-radius:999px;">
                    {category}
                  </span>
                  <span style="background:{mom_bg};color:{mom_color};font-size:11.5px;font-weight:700;padding:2px 8px;border-radius:999px;">
                    {mom_text}
                  </span>
                </div>
              </div>
              {orig_html}
              <div style="margin-top:6px;font-size:12px;color:#64748b;">
                🌐 {sources_text} &nbsp;·&nbsp; {corroboration} 平台印证
              </div>
              <p style="margin:9px 0 0;font-size:14px;font-weight:600;color:#0f172a;line-height:1.55;">{one_liner}</p>
              {why_html}
              {comment_html}
              <div style="margin-top:10px;padding-top:8px;border-top:1px solid #f1f5f9;font-size:12.5px;font-weight:600;">
                {''.join(links)}
              </div>
            </div>
            """
        )

    cn_cards: list[str] = []
    for idx, item in enumerate(cn_items[:cn_top_n], start=1):
        s = item.get("summary") or {}
        title_zh = esc(str(s.get("title_zh") or item.get("title") or "暂无标题"))
        category = esc(str(s.get("category") or "综合热点"))
        one_liner = esc(str(s.get("one_liner") or ""))
        why_hot = esc(str(s.get("why_hot") or ""))
        if why_hot == one_liner:
            why_hot = ""
        platform = esc(str(item.get("platform") or "中文社区"))
        heat = esc(str(item.get("heat_label") or ""))

        why_html = (
            f'<p style="margin:5px 0 0;font-size:13px;color:#475569;line-height:1.55;">{why_hot}</p>'
            if why_hot
            else ""
        )

        cn_cards.append(
            f"""
            <div style="background:#ffffff;border:1px solid #e2e8f0;border-radius:12px;padding:13px 15px;margin-bottom:10px;">
              <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px;">
                <div style="font-size:14.5px;font-weight:700;">
                  <span style="color:#2563eb;margin-right:4px;">#{idx}</span>
                  <a href="{esc(item['url'])}" style="color:#0f172a;text-decoration:none;">{title_zh}</a>
                </div>
                <div style="display:flex;gap:6px;align-items:center;">
                  <span style="background:#fef2f2;color:#b91c1c;font-size:11.5px;font-weight:700;padding:2px 8px;border-radius:999px;">
                    {platform}
                  </span>
                  <span style="background:#f1f5f9;color:#475569;font-size:11.5px;padding:2px 8px;border-radius:999px;">
                    {category}
                  </span>
                </div>
              </div>
              <div style="margin-top:4px;font-size:12px;color:#047857;font-weight:600;">🔥 {heat}</div>
              <p style="margin:6px 0 0;font-size:13.5px;font-weight:600;color:#0f172a;line-height:1.5;">{one_liner}</p>
              {why_html}
            </div>
            """
        )

    site_btn = (
        f"""
        <div style="text-align:center;margin:22px 0 8px;">
          <a href="{esc(site_url)}" style="display:inline-block;background:#2563eb;color:#ffffff;font-size:14px;font-weight:600;
             padding:11px 22px;border-radius:10px;text-decoration:none;">
            🌐 打开完整 Web 看板（全量热点、分类筛选与历史归档）
          </a>
        </div>
        """
        if site_url
        else ""
    )

    cn_section_html = (
        f"""
        <h3 style="margin:22px 0 10px;font-size:15.5px;color:#0f172a;">🇨🇳 中文社区今日热议</h3>
        {''.join(cn_cards)}
        """
        if cn_cards
        else ""
    )

    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head><meta charset="UTF-8" /></head>
<body style="margin:0;padding:16px;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;">
  <div style="max-width:680px;margin:0 auto;">
    <div style="background:linear-gradient(135deg,#0f172a,#312e81);color:#ffffff;border-radius:14px;padding:18px 20px;margin-bottom:16px;">
      <div style="font-size:19px;font-weight:700;">🌍 全网热点情报雷达｜{date_str}</div>
      <div style="margin-top:6px;font-size:13px;color:#cbd5e1;">
        全球全领域爆发热点 {len(global_items)} 条 · 中文社区热议 {len(cn_items)} 条
      </div>
    </div>

    <h3 style="margin:0 0 10px;font-size:15.5px;color:#0f172a;">🔥 全球全领域爆发热点</h3>
    {''.join(global_cards) or '<p style="color:#64748b;">今日暂未抓取到全球爆发热点。</p>'}

    {cn_section_html}
    {site_btn}
    <p style="text-align:center;font-size:12px;color:#94a3b8;margin-top:18px;">
      由 Global Hot Radar 自动生成 · 覆盖全球社区与中文热议
    </p>
  </div>
</body>
</html>"""


def _infer_smtp_host(smtp_user: str) -> str:
    lower = smtp_user.lower()
    if lower.endswith("@qq.com") or lower.endswith("@foxmail.com"):
        return "smtp.qq.com"
    if lower.endswith("@163.com"):
        return "smtp.163.com"
    if lower.endswith("@126.com"):
        return "smtp.126.com"
    if lower.endswith("@gmail.com"):
        return "smtp.gmail.com"
    if lower.endswith("@outlook.com") or lower.endswith("@hotmail.com"):
        return "smtp.office365.com"
    return ""


class MultiChannelNotifier:
    """支持 SMTP 邮件（配合微信 QQ 邮箱提醒）、PushPlus 与 Server酱多通道推送。"""

    def __init__(self, timeout: int = 20) -> None:
        self.timeout = timeout
        self.pushplus_token = os.getenv("PUSHPLUS_TOKEN", "").strip()
        self.serverchan_sendkey = os.getenv("SERVERCHAN_SENDKEY", "").strip()
        self.smtp_user = os.getenv("SMTP_USER", "").strip()
        self.smtp_password = os.getenv("SMTP_PASSWORD", "").strip()
        self.smtp_host = os.getenv("SMTP_HOST", "").strip() or _infer_smtp_host(self.smtp_user)
        self.smtp_port = int(os.getenv("SMTP_PORT", "465").strip() or "465")
        raw_to = os.getenv("EMAIL_TO", "").strip() or self.smtp_user
        self.email_to = [addr.strip() for addr in raw_to.split(",") if addr.strip()]

    @property
    def is_configured(self) -> bool:
        return bool(
            self.pushplus_token
            or self.serverchan_sendkey
            or (self.smtp_user and self.smtp_password and self.smtp_host)
        )

    def send(self, title: str, markdown_content: str, html_content: str = "") -> dict[str, bool]:
        results: dict[str, bool] = {}

        if self.smtp_user and self.smtp_password and self.smtp_host and self.email_to:
            results["email"] = self._send_email(title, html_content or markdown_content, markdown_content)

        if self.pushplus_token:
            results["pushplus"] = self._send_pushplus(title, markdown_content)

        if self.serverchan_sendkey:
            results["serverchan"] = self._send_serverchan(title, markdown_content)

        if not results:
            logger.info("未配置任何推送通道（SMTP_USER / PUSHPLUS_TOKEN / SERVERCHAN_SENDKEY），跳过推送")

        return results

    def _send_email(self, title: str, html_content: str, plain_fallback: str) -> bool:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = Header(title, "utf-8")
        msg["From"] = formataddr((str(Header("全网热点雷达", "utf-8")), self.smtp_user))
        msg["To"] = ", ".join(self.email_to)

        msg.attach(MIMEText(plain_fallback, "plain", "utf-8"))
        msg.attach(MIMEText(html_content, "html", "utf-8"))

        try:
            if self.smtp_port == 465:
                with smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=self.timeout) as server:
                    server.login(self.smtp_user, self.smtp_password)
                    server.sendmail(self.smtp_user, self.email_to, msg.as_string())
            else:
                with smtplib.SMTP(self.smtp_host, self.smtp_port, timeout=self.timeout) as server:
                    server.starttls()
                    server.login(self.smtp_user, self.smtp_password)
                    server.sendmail(self.smtp_user, self.email_to, msg.as_string())
            logger.info("SMTP 邮件推送成功 -> %s", ", ".join(self.email_to))
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("SMTP 邮件推送失败: %s", exc)
            return False

    def _send_pushplus(self, title: str, content: str) -> bool:
        url = "https://www.pushplus.plus/send"
        payload = {
            "token": self.pushplus_token,
            "title": title,
            "content": content,
            "template": "markdown",
        }
        try:
            resp = requests.post(url, json=payload, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") == 200:
                logger.info("PushPlus 推送成功")
                return True
            logger.warning("PushPlus 推送返回异常: %s", data)
            return False
        except (requests.RequestException, ValueError) as exc:
            logger.error("PushPlus 推送失败: %s", exc)
            return False

    def _send_serverchan(self, title: str, content: str) -> bool:
        url = f"https://sctapi.ftqq.com/{self.serverchan_sendkey}.send"
        payload = {
            "title": title[:32],
            "desp": content,
        }
        try:
            resp = requests.post(url, data=payload, timeout=self.timeout)
            resp.raise_for_status()
            data = resp.json()
            if data.get("code") == 0:
                logger.info("Server酱 推送成功")
                return True
            logger.warning("Server酱 推送返回异常: %s", data)
            return False
        except (requests.RequestException, ValueError) as exc:
            logger.error("Server酱 推送失败: %s", exc)
            return False

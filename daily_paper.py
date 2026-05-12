import argparse
import json
import os
import shutil
import subprocess
import sys
import time as time_module
import smtplib
from itertools import islice
from datetime import date, datetime, time, timedelta, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import arxiv
from pypdf import PdfReader
import requests
from dotenv import load_dotenv


load_dotenv()

FEISHU_WEBHOOK_URL = os.getenv("FEISHU_WEBHOOK_URL", "").strip()
DEEPSEEK_API_KEY = os.getenv("DEEPSEEK_API_KEY", "").strip()
DEEPSEEK_API_URL = os.getenv("DEEPSEEK_API_URL", "https://api.deepseek.com/v1/chat/completions").strip()
DEEPSEEK_MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-chat").strip()
EMAIL_ENABLED = os.getenv("EMAIL_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
EMAIL_SMTP_HOST = os.getenv("EMAIL_SMTP_HOST", "").strip()
EMAIL_SMTP_PORT = int(os.getenv("EMAIL_SMTP_PORT", "465"))
EMAIL_SMTP_USE_SSL = os.getenv("EMAIL_SMTP_USE_SSL", "true").strip().lower() in {"1", "true", "yes", "on"}
EMAIL_USERNAME = os.getenv("EMAIL_USERNAME", "").strip()
EMAIL_PASSWORD = os.getenv("EMAIL_PASSWORD", "").strip()
EMAIL_FROM = os.getenv("EMAIL_FROM", EMAIL_USERNAME).strip()
EMAIL_TO = os.getenv("EMAIL_TO", "").strip()

ARXIV_QUERY = os.getenv(
    "ARXIV_QUERY",
    'all:"diffusion model" OR all:"diffusion models" OR all:"image generation" '
    'OR all:"super-resolution" OR all:"sampling acceleration" OR all:convergence '
    'OR all:watermark OR all:memorization OR all:manifold OR all:"discrete diffusion" '
    'OR all:D3PM OR all:"masked diffusion" OR all:"diffusion language model" OR all:DLLM '
    'OR all:multimodal OR all:"change point detection" OR all:changepoint '
    'OR all:"online change point" OR all:"offline change point" OR all:"multiple change points"',
).strip()
ARXIV_CATEGORY_QUERY = os.getenv(
    "ARXIV_CATEGORY_QUERY",
    "cat:cs.AI OR cat:cs.LG OR cat:cs.CV OR cat:cs.CL OR cat:stat.ML OR cat:eess.IV",
).strip()
ARXIV_MAX_RESULTS = int(os.getenv("ARXIV_MAX_RESULTS", "200"))
ARXIV_SORT_BY = os.getenv("ARXIV_SORT_BY", "submittedDate").strip()
ARXIV_BATCH_SIZE = int(os.getenv("ARXIV_BATCH_SIZE", "5"))
ARXIV_MAX_BATCHES = int(os.getenv("ARXIV_MAX_BATCHES", "0"))
TEST_MAX_BATCHES = int(os.getenv("TEST_MAX_BATCHES", "2"))
ARXIV_DELAY_SECONDS = float(os.getenv("ARXIV_DELAY_SECONDS", "10"))
ARXIV_NUM_RETRIES = int(os.getenv("ARXIV_NUM_RETRIES", "5"))
ARXIV_429_RETRY_DELAY_SECONDS = int(os.getenv("ARXIV_429_RETRY_DELAY_SECONDS", "1800"))
ARXIV_429_MAX_RETRIES = int(os.getenv("ARXIV_429_MAX_RETRIES", "1"))
REPORT_TOP_N = int(os.getenv("REPORT_TOP_N", "30"))
AUTO_DAY_LAG_DAYS = int(os.getenv("AUTO_DAY_LAG_DAYS", "2"))

OUTPUT_DIR = Path(os.getenv("OUTPUT_DIR", "reports")).expanduser()
DESKTOP_DIR_VALUE = os.getenv("DESKTOP_DIR", "").strip()
DESKTOP_DIR = Path(DESKTOP_DIR_VALUE).expanduser() if DESKTOP_DIR_VALUE else None
PDF_CACHE_DIR = Path(os.getenv("PDF_CACHE_DIR", "pdf_cache")).expanduser()
TEX_OUTPUT_DIR = Path(os.getenv("TEX_OUTPUT_DIR", "tex_reports")).expanduser()
DELETE_PDFS_AFTER_RUN = os.getenv("DELETE_PDFS_AFTER_RUN", "true").strip().lower() in {"1", "true", "yes", "on"}
FULL_TEXT_MAX_CHARS = int(os.getenv("FULL_TEXT_MAX_CHARS", "80000"))
LATEX_ENGINE = os.getenv("LATEX_ENGINE", "xelatex").strip()
STATE_FILE = Path(os.getenv("STATE_FILE", "state/last_checked.txt")).expanduser()
INITIAL_START_DATE = os.getenv("INITIAL_START_DATE", "2026-05-10T00:00:00").strip()
BEIJING_TZ = ZoneInfo("Asia/Shanghai")

CATEGORY_SCHEMA = {
    "扩散模型": [
        "图像生成",
        "图像超分",
        "推理加速",
        "理论收敛性",
        "水印",
        "记忆性讨论",
        "流形",
    ],
    "离散扩散模型": [
        "推理加速",
        "多模态",
        "收敛性质",
    ],
    "变点检测": [
        "离线变点检测",
        "在线变点检测",
        "多变点检测",
        "变点存在性判断",
    ],
    "其他": [
        "其他",
    ],
}


class ArxivRateLimitError(RuntimeError):
    pass


def require_config() -> None:
    missing = []
    if not DEEPSEEK_API_KEY or DEEPSEEK_API_KEY == "sk-your-deepseek-api-key":
        missing.append("DEEPSEEK_API_KEY")
    if EMAIL_ENABLED:
        email_required = {
            "EMAIL_SMTP_HOST": EMAIL_SMTP_HOST,
            "EMAIL_USERNAME": EMAIL_USERNAME,
            "EMAIL_PASSWORD": EMAIL_PASSWORD,
            "EMAIL_FROM": EMAIL_FROM,
            "EMAIL_TO": EMAIL_TO,
        }
        for key, value in email_required.items():
            if not value:
                missing.append(key)
    if missing:
        names = ", ".join(missing)
        raise RuntimeError(f"Missing config in .env: {names}")


def get_sort_criterion() -> arxiv.SortCriterion:
    sort_map = {
        "relevance": arxiv.SortCriterion.Relevance,
        "lastUpdatedDate": arxiv.SortCriterion.LastUpdatedDate,
        "submittedDate": arxiv.SortCriterion.SubmittedDate,
    }
    return sort_map.get(ARXIV_SORT_BY, arxiv.SortCriterion.SubmittedDate)


def parse_datetime(value: str, end_of_day: bool = False) -> datetime:
    value = value.strip()
    for date_format in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return datetime.strptime(value, date_format)
        except ValueError:
            continue
    try:
        date_value = datetime.strptime(value, "%Y-%m-%d").date()
        if end_of_day:
            return datetime.combine(date_value, time(23, 59, 59))
        return datetime.combine(date_value, time.min)
    except ValueError:
        pass
    raise ValueError(f"Invalid datetime: {value}")


def localize_datetime(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=BEIJING_TZ)
    return value.astimezone(BEIJING_TZ)


def beijing_day_window(day: date) -> tuple[datetime, datetime]:
    start = datetime.combine(day, time.min, tzinfo=BEIJING_TZ)
    end = datetime.combine(day, time(23, 59, 59), tzinfo=BEIJING_TZ)
    return start, end


def yesterday_beijing_window() -> tuple[datetime, datetime]:
    target_day = datetime.now(BEIJING_TZ).date() - timedelta(days=AUTO_DAY_LAG_DAYS)
    return beijing_day_window(target_day)


def format_arxiv_datetime(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y%m%d%H%M")


def get_check_window(args: argparse.Namespace) -> tuple[datetime, datetime]:
    if args.yesterday_beijing:
        if args.start or args.end:
            raise RuntimeError("--yesterday-beijing cannot be combined with --start or --end.")
        return yesterday_beijing_window()

    if args.start:
        start = parse_datetime(args.start)
        end = parse_datetime(args.end, end_of_day=True) if args.end else datetime.now()
        start = localize_datetime(start)
        end = localize_datetime(end)
        if start >= end:
            raise RuntimeError(f"Start time {start.isoformat()} is not before end time {end.isoformat()}")
        return start, end

    if STATE_FILE.exists():
        start = parse_datetime(STATE_FILE.read_text(encoding="utf-8"))
    else:
        start = parse_datetime(INITIAL_START_DATE)
    start = localize_datetime(start)
    end = datetime.now(BEIJING_TZ)
    if start >= end:
        raise RuntimeError(f"Last checked time {start.isoformat()} is not before current time {end.isoformat()}")
    return start, end


def build_arxiv_query(start: datetime, end: datetime) -> str:
    return (
        f"({ARXIV_CATEGORY_QUERY}) AND "
        f"({ARXIV_QUERY}) AND "
        f"submittedDate:[{format_arxiv_datetime(start)} TO {format_arxiv_datetime(end)}]"
    )


def save_last_checked(end: datetime) -> None:
    STATE_FILE.parent.mkdir(parents=True, exist_ok=True)
    STATE_FILE.write_text(end.strftime("%Y-%m-%dT%H:%M:%S") + "\n", encoding="utf-8")


def get_run_limits(args: argparse.Namespace) -> tuple[int, int, int]:
    batch_size = args.batch_size or ARXIV_BATCH_SIZE
    configured_batches = TEST_MAX_BATCHES if args.test else ARXIV_MAX_BATCHES
    max_batches = args.max_batches if args.max_batches is not None else configured_batches
    max_results = args.max_results if args.max_results is not None else ARXIV_MAX_RESULTS

    if batch_size <= 0:
        raise RuntimeError("Batch size must be greater than 0.")
    if max_batches < 0:
        raise RuntimeError("Max batches must be 0 or greater.")
    if max_results < 0:
        raise RuntimeError("Max results must be 0 or greater.")
    return batch_size, max_batches, max_results


def fetch_papers(args: argparse.Namespace) -> tuple[list[arxiv.Result], datetime, datetime, int]:
    start, end = get_check_window(args)
    batch_size, max_batches, max_results = get_run_limits(args)
    client = arxiv.Client(
        page_size=batch_size,
        delay_seconds=ARXIV_DELAY_SECONDS,
        num_retries=ARXIV_NUM_RETRIES,
    )
    query = build_arxiv_query(start, end)
    papers: list[arxiv.Result] = []
    offset = 0
    batches_run = 0

    try:
        while True:
            if max_batches and batches_run >= max_batches:
                break
            remaining = max_results - len(papers) if max_results else batch_size
            if max_results and remaining <= 0:
                break

            current_batch_size = min(batch_size, remaining) if max_results else batch_size
            search_limit = max_results if max_results else offset + current_batch_size
            search = arxiv.Search(
                query=query,
                max_results=search_limit,
                sort_by=get_sort_criterion(),
                sort_order=arxiv.SortOrder.Descending,
            )
            print(
                f"Fetching ArXiv batch {batches_run + 1}: offset={offset}, batch_size={current_batch_size}, search_limit={search_limit}",
                flush=True,
            )
            batch = list(islice(client.results(search, offset=offset), current_batch_size))
            batches_run += 1
            print(f"Fetched {len(batch)} papers in batch {batches_run}.", flush=True)
            if not batch:
                break

            papers.extend(batch)
            offset += len(batch)
            if len(batch) < current_batch_size:
                break
    except arxiv.HTTPError as exc:
        if exc.status == 429:
            wait_seconds = max(60, ARXIV_429_RETRY_DELAY_SECONDS)
            raise ArxivRateLimitError(
                "ArXiv API is rate limiting this computer right now (HTTP 429). "
                f"Please wait at least {wait_seconds} seconds before trying again. "
                "The last checked time was not updated, so no papers were skipped."
            ) from exc
        raise

    return papers, start, end, batches_run


def fetch_papers_with_rate_limit_retry(args: argparse.Namespace) -> tuple[list[arxiv.Result], datetime, datetime, int]:
    attempts = max(0, ARXIV_429_MAX_RETRIES) + 1
    for attempt in range(1, attempts + 1):
        try:
            if attempt > 1:
                print(f"Retrying ArXiv fetch after HTTP 429, attempt {attempt}/{attempts}.", flush=True)
            return fetch_papers(args)
        except ArxivRateLimitError:
            if attempt >= attempts:
                raise
            print(
                f"ArXiv returned HTTP 429. Waiting {ARXIV_429_RETRY_DELAY_SECONDS} seconds before one retry.",
                flush=True,
            )
            time_module.sleep(ARXIV_429_RETRY_DELAY_SECONDS)

    raise RuntimeError("Unexpected ArXiv retry state.")


def paper_categories(paper: arxiv.Result) -> str:
    categories = []
    primary = getattr(paper, "primary_category", "")
    if primary:
        categories.append(primary)
    categories.extend(getattr(paper, "categories", []) or [])
    unique_categories = []
    for category in categories:
        if category not in unique_categories:
            unique_categories.append(category)
    return ", ".join(unique_categories)


def paper_id(paper: arxiv.Result) -> str:
    return paper.get_short_id().replace("/", "_")


def download_paper_pdf(paper: arxiv.Result) -> Path:
    PDF_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    pdf_path = PDF_CACHE_DIR / f"{paper_id(paper)}.pdf"
    if pdf_path.exists() and pdf_path.stat().st_size > 0:
        print(f"Using cached PDF: {pdf_path.name}", flush=True)
        return pdf_path

    print(f"Downloading PDF: {paper.title}", flush=True)
    urls = [
        paper.pdf_url,
        f"https://export.arxiv.org/pdf/{paper.get_short_id()}",
        f"https://arxiv.org/pdf/{paper.get_short_id()}",
    ]
    last_error: Exception | None = None
    for attempt in range(1, ARXIV_NUM_RETRIES + 1):
        for url in urls:
            try:
                response = requests.get(url, timeout=120)
                response.raise_for_status()
                pdf_path.write_bytes(response.content)
                return pdf_path
            except requests.RequestException as exc:
                last_error = exc
        if attempt < ARXIV_NUM_RETRIES:
            time_module.sleep(ARXIV_DELAY_SECONDS)
    raise RuntimeError(f"Failed to download PDF for {paper.title}: {last_error}") from last_error


def extract_pdf_text(pdf_path: Path) -> str:
    reader = PdfReader(str(pdf_path))
    pages = []
    for page_index, page in enumerate(reader.pages, start=1):
        text = page.extract_text() or ""
        text = " ".join(text.split())
        if text:
            pages.append(f"[Page {page_index}] {text}")
    return "\n\n".join(pages).strip()


def get_full_text_for_paper(paper: arxiv.Result) -> tuple[str, bool, Path]:
    pdf_path = download_paper_pdf(paper)
    full_text = extract_pdf_text(pdf_path)
    truncated = len(full_text) > FULL_TEXT_MAX_CHARS
    if truncated:
        full_text = full_text[:FULL_TEXT_MAX_CHARS]
    return full_text, truncated, pdf_path


def deepseek_chat(prompt: str) -> str:
    headers = {
        "Authorization": f"Bearer {DEEPSEEK_API_KEY}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": DEEPSEEK_MODEL,
        "messages": [
            {
                "role": "system",
                "content": (
                    "你是一名严谨的机器学习论文阅读助理。只输出用户要求的 JSON，"
                    "不要使用 Markdown，不要添加解释。"
                ),
            },
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
    }
    response = requests.post(DEEPSEEK_API_URL, headers=headers, json=payload, timeout=90)
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        details = response.text[:1000]
        raise RuntimeError(f"DeepSeek API error {response.status_code}: {details}") from exc
    data = response.json()
    return data["choices"][0]["message"]["content"].strip()


def parse_json_object(raw_text: str) -> dict[str, Any]:
    try:
        return json.loads(raw_text)
    except json.JSONDecodeError:
        start = raw_text.find("{")
        end = raw_text.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise
        return json.loads(raw_text[start : end + 1])


def parse_bool(value: Any, default: bool = True) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "yes", "1", "是", "保留"}:
            return True
        if lowered in {"false", "no", "0", "否", "不保留"}:
            return False
    return default


def category_options_text() -> str:
    lines = []
    for major, minors in CATEGORY_SCHEMA.items():
        lines.append(f"{major}：{', '.join(minors)}")
    return "\n".join(lines)


def normalize_category(major: str, minor: str) -> tuple[str, str]:
    major = major.strip() or "其他"
    minor = minor.strip() or "其他"
    if not major or major == "其他":
        matching_majors = [
            candidate_major
            for candidate_major, minors in CATEGORY_SCHEMA.items()
            if minor in minors
        ]
        if len(matching_majors) == 1:
            major = matching_majors[0]
    if major not in CATEGORY_SCHEMA:
        return "其他", "其他"
    if minor not in CATEGORY_SCHEMA[major]:
        return "其他", "其他"
    return major, minor


def normalize_star_rating(value: Any) -> int:
    if isinstance(value, (int, float)):
        rating = int(value)
    else:
        text = str(value).strip()
        digits = "".join(ch for ch in text if ch.isdigit())
        rating = int(digits[0]) if digits else 3
    return max(1, min(5, rating))


def normalize_analysis(data: dict[str, Any]) -> dict[str, Any]:
    legacy_minor = str(data.get("所属小类", "")).strip()
    major, minor = normalize_category(
        str(data.get("所属大类", "")).strip(),
        legacy_minor,
    )
    normalized = {
        "摘要翻译": str(data.get("摘要翻译", "")).strip(),
        "想完成什么任务": str(data.get("想完成什么任务", "")).strip(),
        "方法是什么": str(data.get("方法是什么", "")).strip(),
        "实验结果是什么": str(data.get("实验结果是什么", "")).strip(),
        "定理或理论性质是什么": str(data.get("定理或理论性质是什么", "")).strip(),
        "一句话介绍": str(data.get("一句话介绍", "")).strip(),
        "所属大类": major,
        "所属小类": minor,
        "星级评分": normalize_star_rating(data.get("星级评分", 3)),
        "是否保留": parse_bool(data.get("是否保留", True)),
        "剔除原因": str(data.get("剔除原因", "")).strip(),
    }
    for key in ("摘要翻译", "想完成什么任务", "方法是什么", "实验结果是什么", "定理或理论性质是什么"):
        if not normalized[key]:
            normalized[key] = "未在摘要中明确说明。"
    if not normalized["一句话介绍"]:
        normalized["一句话介绍"] = normalized["想完成什么任务"]
    if not normalized["是否保留"] and not normalized["剔除原因"]:
        normalized["剔除原因"] = "DeepSeek 判定该论文不属于机器学习、生成模型或泛人工智能方向。"
    return normalized


def analyze_paper(paper: arxiv.Result) -> dict[str, Any]:
    full_text, truncated, pdf_path = get_full_text_for_paper(paper)
    if not full_text:
        full_text = paper.summary
        truncated = False

    prompt = f"""
请通读下面的 ArXiv 论文全文文本，判断它是否属于扩散模型、离散扩散模型、变点检测，或这些方向中的机器学习/生成模型/计算机视觉/自然语言处理/泛人工智能研究。

如果论文只是物理、生物、数学中的 reaction-diffusion / diffusion process，且和机器学习或泛 AI 无关，请将“是否保留”设为 false。

注意：
1. “摘要翻译”只翻译摘要。
2. “想完成什么任务”“方法是什么”“实验结果是什么”“定理或理论性质是什么”必须根据论文全文文本归纳，不要只根据摘要。
3. 如果全文中没有明确实验结果或理论性质，请写“全文中未明确说明”。
4. “星级评分”用 1 到 5 的整数评价该论文与用户关注方向的相关性和潜在阅读价值：5 表示非常相关且值得优先读，1 表示弱相关。
5. “一句话介绍”用一句中文概括论文内容，给进入过滤列表的论文快速浏览用。

请从下面的大类和小类组合中选择，且只能选择一个“所属大类”和一个对应的“所属小类”：
{category_options_text()}

请返回严格 JSON，字段必须完全如下：
{{
  "摘要翻译": "把英文摘要完整但简洁地翻译成中文",
  "想完成什么任务": "根据全文归纳这篇论文要解决或完成的任务",
  "方法是什么": "根据全文归纳核心方法、模型、算法或系统设计",
  "实验结果是什么": "根据全文归纳实验设置、指标和主要结果；如果没有就写全文中未明确说明",
  "定理或理论性质是什么": "根据全文归纳定理、证明、理论性质或理论分析；如果没有就写全文中未明确说明",
  "一句话介绍": "用一句中文概括论文内容",
  "所属大类": "扩散模型/离散扩散模型/变点检测/其他",
  "所属小类": "必须是所属大类下面的小类",
  "星级评分": 5,
  "是否保留": true,
  "剔除原因": ""
}}

标题：{paper.title}
作者：{", ".join(author.name for author in paper.authors)}
ArXiv 类别：{paper_categories(paper)}
摘要：
{paper.summary}

PDF 文本是否因长度限制被截断：{"是" if truncated else "否"}
PDF 本地路径：{pdf_path}

论文全文文本：
{full_text}
""".strip()
    raw = deepseek_chat(prompt)
    analysis = normalize_analysis(parse_json_object(raw))
    analysis["PDF路径"] = str(pdf_path.resolve())
    analysis["全文是否截断"] = truncated
    return analysis


def paper_value_key(item: dict[str, Any]) -> tuple[int, datetime]:
    analysis = item["analysis"]
    return normalize_star_rating(analysis.get("星级评分", 3)), item["paper"].published


def analyze_papers(papers: list[arxiv.Result]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    candidate_kept = []
    filtered = []
    for index, paper in enumerate(papers, start=1):
        print(f"Analyzing paper {index}/{len(papers)}: {paper.title}")
        try:
            analysis = analyze_paper(paper)
        except Exception as exc:
            print(f"Skipping paper after analysis error: {paper.title}. Error: {exc}", flush=True)
            analysis = normalize_analysis(
                {
                    "摘要翻译": "DeepSeek 分析失败，未生成摘要翻译。",
                    "想完成什么任务": "DeepSeek 分析失败，未生成结构化解读。",
                    "方法是什么": "DeepSeek 分析失败，未生成结构化解读。",
                    "实验结果是什么": "DeepSeek 分析失败，未生成结构化解读。",
                    "定理或理论性质是什么": "DeepSeek 分析失败，未生成结构化解读。",
                    "一句话介绍": "该论文在 DeepSeek 分析时出错，已跳过以保证本次报告继续生成。",
                    "所属大类": "其他",
                    "所属小类": "其他",
                    "星级评分": 1,
                    "是否保留": False,
                    "剔除原因": f"DeepSeek 分析失败，已跳过该论文：{exc}",
                }
            )
        item = {"paper": paper, "analysis": analysis}
        if analysis["是否保留"]:
            candidate_kept.append(item)
        else:
            filtered.append(item)

    candidate_kept.sort(key=paper_value_key, reverse=True)
    if REPORT_TOP_N > 0:
        kept = candidate_kept[:REPORT_TOP_N]
        overflow = candidate_kept[REPORT_TOP_N:]
    else:
        kept = candidate_kept
        overflow = []

    for item in overflow:
        analysis = item["analysis"]
        analysis["是否保留"] = False
        analysis["剔除原因"] = f"超过主报告上限 {REPORT_TOP_N} 篇，按 DeepSeek 星级评分和发布时间排序后未进入前 {REPORT_TOP_N}。"
    filtered.extend(overflow)
    return kept, filtered


def format_authors(paper: arxiv.Result) -> str:
    authors = ", ".join(author.name for author in paper.authors[:5])
    if len(paper.authors) > 5:
        authors += " 等"
    return authors


def format_published(paper: arxiv.Result) -> str:
    return paper.published.astimezone().strftime("%Y-%m-%d %H:%M:%S")


def format_paper_block(index: int, item: dict[str, Any]) -> list[str]:
    paper = item["paper"]
    analysis = item["analysis"]
    return [
        f"### {index}. {paper.title}",
        "",
        f"- 作者：{format_authors(paper)}",
        f"- 发布时间：{format_published(paper)}",
        f"- ArXiv 类别：{paper_categories(paper)}",
        f"- 星级评分：{analysis.get('星级评分', 3)}/5",
        f"- 链接：{paper.entry_id}",
        f"- PDF缓存：{'报告生成后删除' if DELETE_PDFS_AFTER_RUN else analysis.get('PDF路径', '')}",
        f"- 全文读取：{'已截断' if analysis.get('全文是否截断') else '完整抽取'}",
        "",
        f"**摘要翻译**：{analysis['摘要翻译']}",
        "",
        f"**想完成什么任务**：{analysis['想完成什么任务']}",
        "",
        f"**方法是什么**：{analysis['方法是什么']}",
        "",
        f"**实验结果是什么**：{analysis['实验结果是什么']}",
        "",
        f"**定理或理论性质是什么**：{analysis['定理或理论性质是什么']}",
        "",
    ]


def build_report_data(
    papers: list[arxiv.Result],
    kept: list[dict[str, Any]],
    filtered: list[dict[str, Any]],
    start: datetime,
    end: datetime,
    batches_run: int,
) -> dict[str, Any]:
    today = datetime.now().strftime("%Y-%m-%d")
    arxiv_start = start.astimezone(timezone.utc)
    arxiv_end = end.astimezone(timezone.utc)
    grouped = {
        major: {minor: [] for minor in minors}
        for major, minors in CATEGORY_SCHEMA.items()
    }
    for item in kept:
        analysis = item["analysis"]
        grouped[analysis["所属大类"]][analysis["所属小类"]].append(item)
    return {
        "today": today,
        "start": start,
        "end": end,
        "arxiv_start": arxiv_start,
        "arxiv_end": arxiv_end,
        "batches_run": batches_run,
        "papers": papers,
        "kept": kept,
        "filtered": filtered,
        "grouped": grouped,
    }


def format_message(report: dict[str, Any]) -> str:
    papers = report["papers"]
    kept = report["kept"]
    filtered = report["filtered"]
    lines = [
        f"# 今日 ArXiv 论文推送 ({report['today']})",
        "",
        f"- 统计区间：{report['start'].strftime('%Y-%m-%d %H:%M:%S')} 到 {report['end'].strftime('%Y-%m-%d %H:%M:%S')}",
        f"- ArXiv UTC 查询区间：{report['arxiv_start'].strftime('%Y-%m-%d %H:%M:%S')} 到 {report['arxiv_end'].strftime('%Y-%m-%d %H:%M:%S')}",
        f"- 查询关键词：{ARXIV_QUERY}",
        f"- 查询类别：{ARXIV_CATEGORY_QUERY}",
        f"- ArXiv 批次数：{report['batches_run']}",
        f"- ArXiv 返回论文数：{len(papers)}",
        f"- 主报告上限：{REPORT_TOP_N if REPORT_TOP_N > 0 else '不限制'}",
        f"- 保留论文数：{len(kept)}",
        f"- 过滤论文数：{len(filtered)}",
        "",
    ]
    if not papers:
        lines.append("本次区间内没有检索到相关论文。")
        return "\n".join(lines).strip()

    if kept:
        for major, minors in CATEGORY_SCHEMA.items():
            major_has_items = any(report["grouped"][major][minor] for minor in minors)
            if not major_has_items:
                continue
            lines.extend([f"## {major}", ""])
            for minor in minors:
                items = report["grouped"][major][minor]
                if not items:
                    continue
                lines.extend([f"### {minor}", ""])
                for index, item in enumerate(items, start=1):
                    lines.extend(format_paper_block(index, item))
    else:
        lines.extend(["## 保留论文", "", "本次没有通过二次筛选的论文。", ""])

    if filtered:
        lines.extend(["## 已过滤论文", ""])
        for index, item in enumerate(filtered, start=1):
            paper = item["paper"]
            analysis = item["analysis"]
            lines.extend(
                [
                    f"{index}. {paper.title}",
                    f"   - 链接：{paper.entry_id}",
                    f"   - 一句话介绍：{analysis.get('一句话介绍', '')}",
                    f"   - 原因：{analysis['剔除原因']}",
                    "",
                ]
            )
    return "\n".join(lines).strip()


def push_to_feishu(content: str) -> None:
    payload = {"msg_type": "text", "content": {"text": content}}
    response = requests.post(FEISHU_WEBHOOK_URL, json=payload, timeout=30)
    response.raise_for_status()
    result = response.json()
    if result.get("code", 0) != 0:
        raise RuntimeError(f"Feishu webhook returned an error: {result}")


def latex_escape(value: Any) -> str:
    text = str(value)
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in text)


def latex_paragraph(label: str, content: str) -> str:
    return f"\\paragraph{{{latex_escape(label)}}}{latex_escape(content)}\n"


def make_latex_report(report: dict[str, Any]) -> str:
    lines = [
        r"\documentclass[11pt,a4paper]{ctexart}",
        r"\usepackage[margin=2.2cm]{geometry}",
        r"\usepackage{hyperref}",
        r"\usepackage{xcolor}",
        r"\usepackage{enumitem}",
        r"\usepackage{titlesec}",
        r"\hypersetup{colorlinks=true, linkcolor=blue!55!black, urlcolor=blue!55!black}",
        r"\setlist[itemize]{leftmargin=1.6em,itemsep=0.2em,topsep=0.2em}",
        r"\titleformat{\section}{\Large\bfseries\color{blue!45!black}}{\thesection}{0.8em}{}",
        r"\titleformat{\subsection}{\large\bfseries\color{black}}{\thesubsection}{0.8em}{}",
        r"\titleformat{\subsubsection}{\normalsize\bfseries}{\thesubsubsection}{0.8em}{}",
        r"\title{ArXiv 论文检索报告}",
        rf"\date{{{latex_escape(report['today'])}}}",
        r"\begin{document}",
        r"\maketitle",
        r"\section{基本信息}",
        r"\begin{itemize}",
        rf"\item 统计区间：{latex_escape(report['start'].strftime('%Y-%m-%d %H:%M:%S'))} 到 {latex_escape(report['end'].strftime('%Y-%m-%d %H:%M:%S'))}",
        rf"\item ArXiv UTC 查询区间：{latex_escape(report['arxiv_start'].strftime('%Y-%m-%d %H:%M:%S'))} 到 {latex_escape(report['arxiv_end'].strftime('%Y-%m-%d %H:%M:%S'))}",
        rf"\item 查询关键词：\texttt{{{latex_escape(ARXIV_QUERY)}}}",
        rf"\item 查询类别：\texttt{{{latex_escape(ARXIV_CATEGORY_QUERY)}}}",
        rf"\item ArXiv 批次数：{report['batches_run']}",
        rf"\item ArXiv 返回论文数：{len(report['papers'])}",
        rf"\item 主报告上限：{latex_escape(str(REPORT_TOP_N if REPORT_TOP_N > 0 else '不限制'))}",
        rf"\item 保留论文数：{len(report['kept'])}",
        rf"\item 过滤论文数：{len(report['filtered'])}",
        r"\end{itemize}",
    ]

    if not report["papers"]:
        lines.extend([r"\section{检索结果}", "本次区间内没有检索到相关论文。", r"\end{document}"])
        return "\n".join(lines)

    if report["kept"]:
        for major, minors in CATEGORY_SCHEMA.items():
            major_has_items = any(report["grouped"][major][minor] for minor in minors)
            if not major_has_items:
                continue
            lines.append(rf"\section{{{latex_escape(major)}}}")
            for minor in minors:
                items = report["grouped"][major][minor]
                if not items:
                    continue
                lines.append(rf"\subsection{{{latex_escape(minor)}}}")
                for index, item in enumerate(items, start=1):
                    paper = item["paper"]
                    analysis = item["analysis"]
                    lines.extend(
                        [
                            rf"\subsubsection{{{index}. {latex_escape(paper.title)}}}",
                            r"\begin{itemize}",
                            rf"\item 作者：{latex_escape(format_authors(paper))}",
                            rf"\item 发布时间：{latex_escape(format_published(paper))}",
                        rf"\item ArXiv 类别：{latex_escape(paper_categories(paper))}",
                        rf"\item 星级评分：{latex_escape(str(analysis.get('星级评分', 3)))}/5",
                        rf"\item 链接：\url{{{paper.entry_id}}}",
                            rf"\item PDF缓存：{latex_escape('报告生成后删除' if DELETE_PDFS_AFTER_RUN else analysis.get('PDF路径', ''))}",
                            rf"\item 全文读取：{latex_escape('已截断' if analysis.get('全文是否截断') else '完整抽取')}",
                            r"\end{itemize}",
                            latex_paragraph("摘要翻译", analysis["摘要翻译"]),
                            latex_paragraph("想完成什么任务", analysis["想完成什么任务"]),
                            latex_paragraph("方法是什么", analysis["方法是什么"]),
                            latex_paragraph("实验结果是什么", analysis["实验结果是什么"]),
                            latex_paragraph("定理或理论性质是什么", analysis["定理或理论性质是什么"]),
                        ]
                    )
    else:
        lines.extend([r"\section{检索结果}", "本次没有通过二次筛选的论文。"])

    if report["filtered"]:
        lines.append(r"\section{已过滤论文}")
        for index, item in enumerate(report["filtered"], start=1):
            paper = item["paper"]
            analysis = item["analysis"]
            lines.extend(
                [
                    rf"\subsection{{{index}. {latex_escape(paper.title)}}}",
                    r"\begin{itemize}",
                    rf"\item 链接：\url{{{paper.entry_id}}}",
                    rf"\item 一句话介绍：{latex_escape(analysis.get('一句话介绍', ''))}",
                    rf"\item 原因：{latex_escape(analysis['剔除原因'])}",
                    r"\end{itemize}",
                ]
            )

    lines.append(r"\end{document}")
    return "\n".join(lines)


def compile_latex(tex_path: Path) -> Path:
    command = [
        LATEX_ENGINE,
        "-interaction=nonstopmode",
        "-halt-on-error",
        tex_path.name,
    ]
    result = subprocess.run(
        command,
        cwd=str(tex_path.parent),
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        timeout=180,
    )
    if result.returncode != 0:
        log_path = tex_path.with_suffix(".log")
        details = result.stdout[-2000:] + "\n" + result.stderr[-2000:]
        raise RuntimeError(f"LaTeX compilation failed. See {log_path}.\n{details}")
    return tex_path.with_suffix(".pdf")


def send_email_with_attachment(report_path: Path, report: dict[str, Any], is_test_run: bool) -> None:
    if not EMAIL_ENABLED:
        return

    subject_prefix = "[TEST] " if is_test_run else ""
    subject = f"{subject_prefix}ArXiv 论文报告 {report['today']}"
    body = (
        f"你好，\n\n"
        f"附件是今天的 ArXiv 报告。\n\n"
        f"统计区间：{report['start'].strftime('%Y-%m-%d %H:%M:%S')} 到 {report['end'].strftime('%Y-%m-%d %H:%M:%S')}\n"
        f"批次数：{report['batches_run']}\n"
        f"返回论文数：{len(report['papers'])}\n"
        f"保留论文数：{len(report['kept'])}\n"
        f"过滤论文数：{len(report['filtered'])}\n\n"
        f"--\nArXiv Daily Paper Bot"
    )

    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = EMAIL_FROM
    message["To"] = EMAIL_TO
    message.set_content(body)
    message.add_attachment(
        report_path.read_bytes(),
        maintype="application",
        subtype="pdf",
        filename=report_path.name,
    )

    if EMAIL_SMTP_USE_SSL:
        with smtplib.SMTP_SSL(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT, timeout=60) as server:
            server.login(EMAIL_USERNAME, EMAIL_PASSWORD)
            server.send_message(message)
    else:
        with smtplib.SMTP(EMAIL_SMTP_HOST, EMAIL_SMTP_PORT, timeout=60) as server:
            server.starttls()
            server.login(EMAIL_USERNAME, EMAIL_PASSWORD)
            server.send_message(message)


def save_report(report: dict[str, Any], start: datetime, end: datetime, is_test_run: bool = False) -> tuple[Path, Path | None, Path]:
    today = datetime.now().strftime("%Y-%m-%d")
    if is_test_run:
        start_label = start.strftime("%Y-%m-%d")
        end_label = end.strftime("%Y-%m-%d")
        base_name = f"arxiv_daily_paper_test_{start_label}_to_{end_label}"
    else:
        base_name = f"arxiv_daily_paper_{today}"

    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    TEX_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    tex_path = TEX_OUTPUT_DIR / f"{base_name}.tex"
    tex_path.write_text(make_latex_report(report), encoding="utf-8")
    compiled_pdf_path = compile_latex(tex_path)
    report_path = OUTPUT_DIR / f"{base_name}.pdf"
    shutil.copy2(compiled_pdf_path, report_path)

    desktop_path = None
    if DESKTOP_DIR is not None:
        DESKTOP_DIR.mkdir(parents=True, exist_ok=True)
        desktop_path = DESKTOP_DIR / report_path.name
        if desktop_path.resolve() != report_path.resolve():
            shutil.copy2(report_path, desktop_path)

    return report_path.resolve(), desktop_path.resolve() if desktop_path else None, tex_path.resolve()


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fetch and summarize ArXiv papers.")
    parser.add_argument("--start", help="Temporary start time, for example 2026-05-04.")
    parser.add_argument("--end", help="Temporary end time, for example 2026-05-06.")
    parser.add_argument(
        "--yesterday-beijing",
        action="store_true",
        help="Fetch the configured delayed full Beijing-time day and ignore state/last_checked.txt.",
    )
    parser.add_argument("--test", action="store_true", help="Run in test mode and do not update state.")
    parser.add_argument("--batch-size", type=int, help="Override ARXIV_BATCH_SIZE for this run.")
    parser.add_argument("--max-batches", type=int, help="Override max batch count for this run. 0 means unlimited.")
    parser.add_argument("--max-results", type=int, help="Override ARXIV_MAX_RESULTS for this run. 0 means unlimited.")
    parser.add_argument(
        "--no-update-state",
        action="store_true",
        help="Do not update state/last_checked.txt after this run.",
    )
    return parser.parse_args()


def should_update_state(args: argparse.Namespace) -> bool:
    return not (args.start or args.yesterday_beijing or args.test or args.no_update_state)


def cleanup_downloaded_pdfs(report: dict[str, Any]) -> int:
    if not DELETE_PDFS_AFTER_RUN:
        return 0

    cache_root = PDF_CACHE_DIR.resolve()
    removed = 0
    seen: set[Path] = set()
    for item in report["kept"] + report["filtered"]:
        pdf_value = item["analysis"].get("PDF路径", "")
        if not pdf_value:
            continue
        pdf_path = Path(pdf_value).expanduser()
        try:
            resolved = pdf_path.resolve()
            resolved.relative_to(cache_root)
        except (OSError, ValueError):
            continue
        if resolved in seen or not resolved.exists():
            continue
        seen.add(resolved)
        resolved.unlink()
        removed += 1
    return removed


def main() -> int:
    args = parse_args()
    require_config()
    papers, start, end, batches_run = fetch_papers_with_rate_limit_retry(args)
    kept, filtered = analyze_papers(papers) if papers else ([], [])
    report = build_report_data(papers, kept, filtered, start, end, batches_run)
    report_path, desktop_path, tex_path = save_report(report, start, end, is_test_run=bool(args.start or args.test))
    if should_update_state(args):
        save_last_checked(end)
        print(f"Updated last checked time to {end.strftime('%Y-%m-%dT%H:%M:%S')}")
    else:
        print("Skipped updating last checked time for this test run.")
    print(f"Fetched {len(papers)} papers in {batches_run} batches.")
    print(f"Kept {len(kept)} papers and filtered {len(filtered)} papers.")
    print(f"Saved LaTeX source to {tex_path}")
    print(f"Saved report to {report_path}")
    if desktop_path:
        print(f"Copied report to {desktop_path}")
    send_email_with_attachment(report_path, report, is_test_run=bool(args.start or args.test))
    if EMAIL_ENABLED:
        print(f"Emailed report to {EMAIL_TO}")
    removed_pdfs = cleanup_downloaded_pdfs(report)
    if DELETE_PDFS_AFTER_RUN:
        print(f"Deleted {removed_pdfs} downloaded paper PDFs from {PDF_CACHE_DIR.resolve()}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"Error: {exc}", file=sys.stderr)
        raise SystemExit(1)

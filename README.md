# ArXiv Daily Paper Push

ArXiv Daily Paper Push is a configurable daily paper discovery and report generation tool for research areas you care about. You can define major research areas, assign a preset group of ArXiv keywords to each area, and then define minor categories under those areas so that papers are organized into a taxonomy instead of arriving as a flat list.

For each run, the script searches ArXiv within a scheduled time window and collects all papers that match the configured keyword and category filters. It downloads candidate PDFs, extracts full-text content, and asks DeepSeek to screen, classify, summarize, and produce structured paper analysis. The highest-ranked papers, controlled by `REPORT_TOP_N`, receive detailed introductions in the final report, while the remaining filtered papers are kept with a one-sentence description and filtering reason.

The generated report is compiled into a PDF and can be delivered by email through SMTP. The project is designed for both local testing and server deployment, so you can place it on a remote machine and run it automatically with cron or another scheduler.

You can download this project and, with the help of coding assistants such as Codex or Claude Code, adjust the configuration files and taxonomy so the daily report better matches the research areas you care about.

## Features

- Configurable topic taxonomy with major areas, minor categories, and keyword filters.
- Full-text PDF extraction for paper screening, classification, and structured summaries.
- Ranked report generation with detailed entries for top papers and compact entries for filtered papers.
- LaTeX/PDF output with optional SMTP email delivery.
- Incremental state and scheduler-friendly behavior for unattended daily runs.

## Requirements

- Python 3.10 or newer.
- A DeepSeek API key.
- A LaTeX distribution with `xelatex` if PDF output is required.
- Optional: SMTP credentials for email delivery.

Install Python dependencies:

```bash
pip install -r requirements.txt
```

## Configuration

Copy the example environment file and fill in your own credentials:

```bash
cp .env.example .env
```

On Windows PowerShell:

```powershell
Copy-Item .env.example .env
notepad .env
```

Important settings:

- `DEEPSEEK_API_KEY`: DeepSeek API key.
- `DEEPSEEK_API_URL`: DeepSeek-compatible chat completion endpoint.
- `DEEPSEEK_MODEL`: model name used for screening and summarization.
- `EMAIL_ENABLED`: set to `true` to send reports by email.
- `EMAIL_SMTP_HOST`, `EMAIL_SMTP_PORT`, `EMAIL_USERNAME`, `EMAIL_PASSWORD`: SMTP settings.
- `EMAIL_FROM`, `EMAIL_TO`: sender and recipient email addresses.
- `ARXIV_QUERY`: keyword query for ArXiv.
- `ARXIV_CATEGORY_QUERY`: ArXiv category filter.
- `ARXIV_BATCH_SIZE`: number of ArXiv records fetched per batch.
- `ARXIV_MAX_BATCHES`: maximum number of batches for normal runs. `0` means unlimited until no more results are returned.
- `TEST_MAX_BATCHES`: maximum number of batches in test mode.
- `ARXIV_MAX_RESULTS`: maximum number of candidate papers passed into analysis. `0` means unlimited.
- `REPORT_TOP_N`: maximum number of high-value papers shown in the main report.
- `AUTO_DAY_LAG_DAYS`: number of days to look back for automatic daily mode.
- `OUTPUT_DIR`: generated report directory.
- `DESKTOP_DIR`: optional directory where a second copy of the report is written. Leave empty to skip the extra copy.
- `PDF_CACHE_DIR`: temporary paper PDF cache directory.
- `DELETE_PDFS_AFTER_RUN`: delete downloaded paper PDFs after a successful run.
- `TEX_OUTPUT_DIR`: LaTeX source and intermediate output directory.
- `FULL_TEXT_MAX_CHARS`: maximum full-text characters sent per paper.
- `LATEX_ENGINE`: LaTeX compiler, usually `xelatex`.
- `STATE_FILE`: incremental run state file.
- `INITIAL_START_DATE`: start time used when `STATE_FILE` does not exist.

## Usage

Run a delayed full Beijing-time day. With the default `AUTO_DAY_LAG_DAYS=2`, a run on May 12 checks May 10:

```bash
python daily_paper.py --yesterday-beijing
```

Run a test over a fixed date range without updating state:

```bash
python daily_paper.py --start 2026-05-04 --end 2026-05-06 --test
```

Limit a test run:

```bash
python daily_paper.py --start 2026-05-04 --end 2026-05-06 --test --max-batches 1 --batch-size 5
```

Run incrementally from `state/last_checked.txt` to the current time:

```bash
python daily_paper.py
```

Generated files are written to:

- `reports/`: final PDF reports.
- `tex_reports/`: LaTeX source and compiler output.
- `pdf_cache/`: downloaded paper PDFs, unless deleted after the run.
- `state/last_checked.txt`: incremental search state.

## Scheduling

Linux/macOS cron example:

```cron
0 1 * * * cd /path/to/arxiv_daily_paper_push && /path/to/venv/bin/python daily_paper.py --yesterday-beijing >> logs/daily.log 2>&1
```

Windows Task Scheduler example:

- Program/script: `C:\path\to\arxiv_daily_paper_push\run_arxiv.bat`
- Start in: `C:\path\to\arxiv_daily_paper_push`
- Trigger: daily at the time you want the report to run.

## Repository Hygiene

Do not commit local secrets or generated artifacts. The included `.gitignore` excludes:

- `.env` and deployment keys.
- Python caches and virtual environments.
- logs, temporary files, downloaded PDFs, generated reports, and LaTeX build output.

Before publishing, run a secret scan with your preferred tool, for example:

```bash
gitleaks detect --source .
```

## Notes

The topic taxonomy and prompts are currently tailored to diffusion models, discrete diffusion, change point detection, and related machine learning areas. Adjust `ARXIV_QUERY`, `ARXIV_CATEGORY_QUERY`, and the category schema in `daily_paper.py` for other research areas.

## Acknowledgements

This project is modified based on [NN0202/arxiv_daily_paper_push](https://github.com/NN0202/arxiv_daily_paper_push). Thanks to the original author for their contribution.

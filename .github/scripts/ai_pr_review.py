"""Automated AI Pull Request Reviewer powered by Google Gemini REST API.

Uses only the Python standard library (zero third-party dependencies) so it can run
in GitHub Actions with near-zero startup overhead. Designed for Metric Patrol (v3.1)
to provide Senior CTO & Security Review feedback on every Pull Request.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import urllib.error
import urllib.request

MAX_DIFF_CHARS = 40_000
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"

SYSTEM_PROMPT = """You are a Senior CTO and Principal Security Reviewer auditing a Pull Request for
**Metric Patrol** — an Autonomous AI Analytics & DWH Agent Platform built on Python 3.11+,
ClickHouse (`marts.*` read-only + `ops.*` operational state), a no-egress Docker Python Sandbox,
Slack HITL workflows, and governed Google Sheets sync.

Review the PR diff rigorously across these dimensions:
1. **Security & Guardrails:**
   - Secret hygiene (no hardcoded keys, tokens, credentials, or NDA/production data).
   - Python Sandbox isolation (AST policy validator completeness, Docker `--network=none` / `--read-only` / non-root / zero `.env` passthrough).
   - ClickHouse role isolation (`CH_RO_USER` quotas vs. `CH_OPS_USER` operational writes).
   - Google Sheets governance (`read_only` / `append_only` / `append_or_update_by_key`, `writable_columns` allowlist, formula protection, Slack `SLACK_APPROVER_IDS` RBAC & HITL gates).
2. **Architecture & Code Quality:**
   - Separation of concerns, typing, deterministic token-budget enforcement, idempotency, FinOps caps (`MAX_DAILY_COST_USD`), and offline testability.

Respond in concise, executive-ready English Markdown using EXACTLY these sections:
### Summary
### Security & Guardrails Check
### Strengths
### Actionable Suggestions
### Verdict

Keep feedback concrete (reference exact file paths and symbols from the diff). Do not invent files or issues not present in the diff."""


def _run_git(args: list[str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return ""
    return proc.stdout


def collect_pr_context(base_ref: str) -> tuple[str, str]:
    """Collect changed file summary and unified diff against `base_ref`."""
    changed_files = _run_git(["diff", "--name-status", f"{base_ref}...HEAD"])
    if not changed_files.strip():
        changed_files = _run_git(["diff", "--name-status", base_ref, "HEAD"])

    raw_diff = _run_git(["diff", "--no-color", f"{base_ref}...HEAD"])
    if not raw_diff.strip():
        raw_diff = _run_git(["diff", "--no-color", base_ref, "HEAD"])

    if len(raw_diff) > MAX_DIFF_CHARS:
        omitted = len(raw_diff) - MAX_DIFF_CHARS
        raw_diff = (
            f"{raw_diff[:MAX_DIFF_CHARS]}\n\n"
            f"... [diff truncated by {omitted} characters to fit ~{MAX_DIFF_CHARS:,} char budget] ..."
        )

    return changed_files.strip(), raw_diff.strip()


def call_gemini_review(
    *,
    api_key: str,
    model: str,
    pr_title: str,
    changed_files: str,
    diff_text: str,
) -> str:
    """Invoke the Gemini REST API (`generateContent`) using stdlib urllib."""
    endpoint = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    user_message = (
        f"Pull Request Title: {pr_title}\n\n"
        f"Changed Files:\n```\n{changed_files or '(none)'}\n```\n\n"
        f"Unified Diff:\n```diff\n{diff_text or '(empty diff)'}\n```"
    )

    payload = {
        "system_instruction": {"parts": [{"text": SYSTEM_PROMPT}]},
        "contents": [{"role": "user", "parts": [{"text": user_message}]}],
        "generationConfig": {
            "temperature": 0.2,
            "maxOutputTokens": 4096,
        },
    }

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"Gemini API HTTP {exc.code}: {err_body}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Gemini API connection failed: {exc.reason}") from exc

    candidates = body.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini API returned no candidates: {json.dumps(body)[:400]}")

    parts = candidates[0].get("content", {}).get("parts", [])
    text_chunks = [
        part.get("text", "")
        for part in parts
        if isinstance(part, dict) and not part.get("thought")
    ]
    review = "\n".join(chunk for chunk in text_chunks if chunk).strip()
    if not review:
        raise RuntimeError("Gemini API returned an empty review body.")
    return review


def post_pr_comment(*, repo: str, pr_number: str, gh_token: str, body: str) -> None:
    """Publish the AI review comment to the Pull Request via GitHub REST API."""
    url = f"https://api.github.com/repos/{repo}/issues/{pr_number}/comments"
    req = urllib.request.Request(
        url,
        data=json.dumps({"body": body}).encode("utf-8"),
        headers={
            "Accept": "application/vnd.github+json",
            "Authorization": f"Bearer {gh_token}",
            "X-GitHub-Api-Version": "2022-11-28",
            "Content-Type": "application/json",
            "User-Agent": "metric-patrol-ai-pr-reviewer",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            if resp.status not in (200, 201):
                raise RuntimeError(f"Unexpected GitHub API status: {resp.status}")
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"GitHub API HTTP {exc.code}: {err_body}") from exc


def main() -> int:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        print("Skipping AI PR review: GEMINI_API_KEY is not set (fork-safe exit).")
        return 0

    model = os.environ.get("GEMINI_MODEL", DEFAULT_GEMINI_MODEL).strip() or DEFAULT_GEMINI_MODEL
    base_ref = os.environ.get("BASE_REF", "origin/main").strip() or "origin/main"
    pr_title = os.environ.get("PR_TITLE", "Pull Request").strip()
    pr_number = os.environ.get("PR_NUMBER", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    gh_token = (os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or "").strip()

    changed_files, diff_text = collect_pr_context(base_ref)
    if not changed_files and not diff_text:
        print(f"Skipping AI PR review: empty diff against {base_ref}.")
        return 0

    review_md = call_gemini_review(
        api_key=api_key,
        model=model,
        pr_title=pr_title,
        changed_files=changed_files,
        diff_text=diff_text,
    )

    comment_body = (
        "## AI CTO & Security PR Review\n\n"
        f"{review_md}\n\n"
        "---\n"
        f"*Automated review generated by Metric Patrol CI using `{model}`.*"
    )

    if repo and pr_number and gh_token:
        post_pr_comment(
            repo=repo,
            pr_number=pr_number,
            gh_token=gh_token,
            body=comment_body,
        )
        print(f"Posted Gemini AI PR review comment on {repo}#{pr_number} using {model}.")
    else:
        print("PR metadata/token not set — printing review to stdout:\n")
        print(comment_body)

    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Persistent failure ledger (~/lsm-verify-runs/ledger.json + ledger.md) updated per case across runs."""
from __future__ import annotations

import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any


def _now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _recent_commits_for(tool: str, repo_root: Path | None = None) -> list[str]:
    try:
        root = repo_root or Path(__file__).resolve().parents[3]
        out = subprocess.run(
            ["/usr/bin/git", "log", "-n", "5", "--oneline", "-S", tool, "--", "src/logic_studio_mcp"],
            cwd=str(root),
            capture_output=True,
            text=True,
            timeout=3,
        )
        if out.returncode == 0 and out.stdout.strip():
            return out.stdout.strip().splitlines()[:5]
    except Exception:
        pass
    return []


class FailureLedger:
    """Maintains persistent ledger.json and ledger.md across verification runs."""

    def __init__(self, runs_dir: Path, repo_root: Path | None = None) -> None:
        self.runs_dir = Path(runs_dir)
        self.runs_dir.mkdir(parents=True, exist_ok=True)
        self.json_path = self.runs_dir / "ledger.json"
        self.md_path = self.runs_dir / "ledger.md"
        self.repo_root = repo_root
        self.data: dict[str, Any] = self._load()

    def _load(self) -> dict[str, Any]:
        if self.json_path.exists():
            try:
                d = json.loads(self.json_path.read_text(encoding="utf-8"))
                if isinstance(d, dict) and isinstance(d.get("entries"), dict):
                    return d
            except Exception:
                pass
        return {"updated_at": _now_iso(), "entries": {}}

    def record(
        self,
        tool: str,
        result: dict[str, Any],
        *,
        bundle_info: dict[str, Any] | None = None,
        hypothesis: str | None = None,
    ) -> dict[str, Any] | None:
        """Update the ledger immediately as a case finishes, and flush ledger.json + ledger.md."""
        status = str(result.get("status") or "")
        now = _now_iso()
        entries: dict[str, Any] = self.data.setdefault("entries", {})
        existing = entries.get(tool)

        if status == "pass":
            if existing is None:
                return None
            existing["last_seen"] = now
            existing["attempts"] = int(existing.get("attempts", 0)) + 1
            existing["consecutive_passes"] = int(existing.get("consecutive_passes", 0)) + 1
            existing["consecutive_fails"] = 0
            existing["status"] = "resolved"
            existing["flaky"] = bool(existing.get("ever_failed", True))
            if hypothesis is not None:
                existing["hypothesis"] = hypothesis
            self.save()
            return existing

        if status not in ("fail", "blocked"):
            return None

        entry = dict(existing) if existing else {
            "tool": tool,
            "first_seen": now,
            "attempts": 0,
            "consecutive_fails": 0,
            "consecutive_passes": 0,
            "ever_passed": False,
            "ever_failed": False,
            "flaky": False,
            "hypothesis": "",
        }
        if existing and int(existing.get("consecutive_passes", 0)) > 0:
            entry["ever_passed"] = True
        entry["ever_failed"] = True
        entry["status"] = status
        entry["last_seen"] = now
        entry["attempts"] = int(entry.get("attempts", 0)) + 1
        entry["consecutive_fails"] = int(entry.get("consecutive_fails", 0)) + 1
        entry["consecutive_passes"] = 0
        entry["flaky"] = bool(entry.get("ever_passed"))
        entry["last_error"] = str(result.get("error") or result.get("reason") or "")[:300]
        entry["blocked_by"] = result.get("blocked_by")
        entry["screenshot"] = result.get("screenshot")
        if bundle_info:
            entry["failing_step"] = bundle_info.get("failing_step") or entry.get("failing_step") or ""
            entry["route"] = bundle_info.get("route") or entry.get("route") or "unknown"
            entry["expected"] = bundle_info.get("expected")
            entry["observed"] = bundle_info.get("observed")
            entry["bundle_dir"] = bundle_info.get("bundle_dir")
            entry["bundle_summary"] = bundle_info.get("summary_md")
        else:
            entry.setdefault("failing_step", "")
            entry.setdefault("route", "unknown")
        if not entry.get("commits"):
            entry["commits"] = _recent_commits_for(tool, self.repo_root)
        if hypothesis is not None:
            entry["hypothesis"] = hypothesis
        entries[tool] = entry
        self.save()
        return entry

    def save(self) -> None:
        self.data["updated_at"] = _now_iso()
        tmp = self.json_path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.data, indent=2, default=str), encoding="utf-8")
        tmp.replace(self.json_path)
        self.md_path.write_text(self.render_markdown(), encoding="utf-8")

    def render_markdown(self) -> str:
        bt = chr(96)
        entries = list(self.data.get("entries", {}).values())
        active = [e for e in entries if e.get("status") in ("fail", "blocked")]
        resolved = [e for e in entries if e.get("status") == "resolved"]
        active.sort(key=lambda e: (-int(e.get("consecutive_fails", 0)), str(e.get("tool", ""))))
        lines = [
            "# Live Verification Failure Ledger",
            "",
            f"- Updated: {self.data.get('updated_at')}",
            f"- Active failing/blocked: {len(active)} | Resolved: {len(resolved)}",
            "",
            "## Active Failures & Blocked Cases",
            "",
            "| Tool | Status | Streak (F/P) | Flaky | Step | Route | Blocked By | Last Error | Bundle | Hypothesis |",
            "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
        ]
        for e in active:
            err = str(e.get("last_error") or "").replace("|", "/").replace("\n", " ")[:120]
            hyp = str(e.get("hypothesis") or "").replace("|", "/").replace("\n", " ")[:100]
            bdir = str(e.get("bundle_dir") or "")
            streak = f"{e.get('consecutive_fails', 0)}F / {e.get('consecutive_passes', 0)}P"
            lines.append(
                f"| {bt}{e['tool']}{bt} | {e['status']} | {streak} | {'yes' if e.get('flaky') else 'no'} | "
                f"{e.get('failing_step','')} | {e.get('route','')} | {e.get('blocked_by') or ''} | "
                f"{err} | {bt}{bdir}{bt} | {hyp} |"
            )
        if resolved:
            lines += ["", "## Recently Resolved", "", "| Tool | Attempts | Last Seen | Flaky |", "| --- | --- | --- | --- |"]
            for e in sorted(resolved, key=lambda x: str(x.get("last_seen", "")), reverse=True)[:30]:
                lines.append(f"| {bt}{e['tool']}{bt} | {e.get('attempts', 0)} | {e.get('last_seen', '')} | {'yes' if e.get('flaky') else 'no'} |")
        return "\n".join(lines) + "\n"

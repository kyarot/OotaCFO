"""Structured JSON and Markdown dry-run/import audit report generator."""

from __future__ import annotations

from collections import Counter
from typing import Any

from app.ingestion.file_validator import ValidatedUploadFile
from app.ingestion.staging import StagingBatchResult


def build_import_report(
    *,
    files: list[ValidatedUploadFile],
    staging: StagingBatchResult,
    dry_run: bool = True,
    storage_status: dict[str, Any] | None = None,
    conflict_summary: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Assemble machine-readable audit report matching ValidationSummary and CTO review needs."""
    severity_counts = Counter(f.severity for f in staging.findings)
    code_counts = Counter((f.severity, f.error_code) for f in staging.findings)

    datasets_summary: list[dict[str, Any]] = []
    for ds in staging.datasets:
        ds_errors = sum(1 for f in ds.findings if f.severity in ("ERROR", "FATAL"))
        ds_warnings = sum(1 for f in ds.findings if f.severity == "WARNING")
        if ds.rejected_rows > 0 or ds_errors > 0:
            status = "failed" if ds.accepted_rows == 0 else "partial"
        elif ds_warnings > 0:
            status = "warning"
        else:
            status = "passed"
        datasets_summary.append(
            {
                "dataset": ds.source_sheet,
                "dataset_kind": ds.dataset_kind.value,
                "category": ds.category,
                "total_rows": ds.total_rows,
                "accepted": ds.accepted_rows,
                "rejected": ds.rejected_rows,
                "errors": ds_errors,
                "warnings": ds_warnings,
                "status": status,
                "unknown_columns": ds.unknown_columns,
            }
        )

    return {
        "dry_run": dry_run,
        "files": [
            {
                "filename": f.original_filename,
                "safe_filename": f.safe_filename,
                "extension": f.extension,
                "size_bytes": f.size_bytes,
                "sha256": f.sha256,
            }
            for f in files
        ],
        "storage_status": storage_status,
        "unknown_sheets": staging.unknown_sheets,
        "totals": {
            "total_canonical_rows": staging.total_canonical_rows,
            "accepted_canonical_rows": staging.accepted_canonical_rows,
            "rejected_canonical_rows": staging.rejected_canonical_rows,
            "snapshot_datasets": sum(1 for d in staging.datasets if d.category in ("derived", "documentation")),
            "fatal_count": severity_counts.get("FATAL", 0),
            "error_count": severity_counts.get("ERROR", 0),
            "warning_count": severity_counts.get("WARNING", 0),
            "info_count": severity_counts.get("INFO", 0),
        },
        "datasets": datasets_summary,
        "reconciliation_summary": staging.reconciliation_summary,
        "conflicts": conflict_summary or {"has_conflicts": False, "details": []},
        "finding_breakdown": [
            {"severity": sev, "error_code": code, "count": cnt}
            for (sev, code), cnt in sorted(code_counts.items())
        ],
        "errors": [f.to_dict() for f in staging.findings if f.severity in ("FATAL", "ERROR")],
        "warnings_sample": [f.to_dict() for f in staging.findings if f.severity == "WARNING"][:50],
    }


def render_markdown_dry_run_report(report: dict[str, Any]) -> str:
    """Render concise Markdown audit report for CTO dry-run inspection."""
    lines = [
        "# Oota CFO — Phase 2C Ingestion Dry-Run Report",
        "",
        f"- **Mode:** `{'DRY-RUN (zero DB writes)' if report['dry_run'] else 'LIVE COMMIT'}`",
    ]
    for f in report["files"]:
        lines.append(
            f"- **Source File:** `{f['filename']}` (`{f['size_bytes']:,}` bytes, SHA-256: `{f['sha256']}`)"
        )
    t = report["totals"]
    lines.extend(
        [
            f"- **Canonical Rows:** `{t['total_canonical_rows']}` total | `{t['accepted_canonical_rows']}` accepted | `{t['rejected_canonical_rows']}` rejected",
            f"- **Findings:** `{t['fatal_count']}` FATAL | `{t['error_count']}` ERROR | `{t['warning_count']}` WARNING | `{t['info_count']}` INFO",
            "",
            "## Worksheet & Dataset Results",
            "",
            "| Sheet / Dataset | Kind | Category | Total Rows | Accepted | Rejected | Errors | Warnings | Status |",
            "|---|---|---|---:|---:|---:|---:|---:|---|",
        ]
    )
    for d in report["datasets"]:
        lines.append(
            f"| `{d['dataset']}` | `{d['dataset_kind']}` | `{d['category']}` | {d['total_rows']} | {d['accepted']} | {d['rejected']} | {d['errors']} | {d['warnings']} | `{d['status']}` |"
        )

    lines.extend(["", "## Finding Breakdown by Code", "", "| Severity | Code | Count |", "|---|---|---:|"])
    for item in report["finding_breakdown"]:
        lines.append(f"| `{item['severity']}` | `{item['error_code']}` | {item['count']} |")

    lines.extend(["", "## Cross-Sheet Reconciliation Summary", ""])
    for k, v in report.get("reconciliation_summary", {}).items():
        lines.append(f"- **`{k}`:** `{v}`")

    return "\n".join(lines) + "\n"

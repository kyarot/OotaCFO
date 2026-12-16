import { Check, CircleAlert, Download, LoaderCircle } from "lucide-react";
import { useState } from "react";
import {
  buildErrorReportCsv,
  type CommitProgressEvent,
  type ImportResult,
} from "@/lib/import-service";

const th = "px-4 py-2.5 text-left text-xs font-medium text-muted-foreground";
const td = "px-4 py-3 text-sm";

function formatPreviewValue(val: unknown): string {
  if (val === null || val === undefined) return "—";
  if (typeof val === "object") return JSON.stringify(val);
  return String(val);
}

export function ValidationSummary({
  result,
  committing = false,
  commitProgress = null,
  commitLogs = [],
  onConfirmCommit,
}: {
  result: ImportResult;
  committing?: boolean;
  commitProgress?: CommitProgressEvent | null;
  commitLogs?: string[];
  onConfirmCommit?: (acknowledgeWarnings: boolean) => void;
}) {
  const [ackWarnings, setAckWarnings] = useState(false);
  const rejected = result.datasets.reduce((n, d) => n + d.rejected, 0) || result.errors.length;
  const hasErrors = rejected > 0 || (result.errorCount ?? 0) > 0;
  const warningsCount = result.warningCount ?? result.warningsSample?.length ?? 0;
  const requiresAck = Boolean(result.requiresWarningAcknowledgement && warningsCount > 0);
  const isCommitted = result.dryRun === false && result.status !== "duplicate";
  const previewDatasets = result.datasets.filter(
    (d) =>
      d.previewRows && d.previewRows.length > 0 && d.previewColumns && d.previewColumns.length > 0,
  );

  const downloadReport = () => {
    const blob = new Blob([buildErrorReportCsv(result.errors)], { type: "text/csv" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "import-error-report.csv";
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <section className="space-y-4" aria-live="polite">
      {hasErrors ? (
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <p className="flex items-center gap-2 text-sm font-medium">
            <CircleAlert className="h-4 w-4 shrink-0 text-destructive" aria-hidden="true" />
            {rejected > 0
              ? `${rejected} ${rejected === 1 ? "row was" : "rows were"} rejected during validation.`
              : `${result.errorCount ?? result.errors.length} validation error(s) found.`}
          </p>
          {result.errors.length > 0 && (
            <button
              type="button"
              onClick={downloadReport}
              className="btn-3d-light inline-flex items-center justify-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium"
            >
              <Download className="h-4 w-4" aria-hidden="true" />
              Download error report
            </button>
          )}
        </div>
      ) : (
        <div className="flex flex-col gap-2 sm:flex-row sm:items-center sm:justify-between">
          <p className="flex items-center gap-2 text-sm font-medium">
            <span className="flex h-4 w-4 items-center justify-center rounded-full bg-foreground">
              <Check className="h-2.5 w-2.5 text-background" strokeWidth={3} aria-hidden="true" />
            </span>
            {isCommitted
              ? "Committed to database successfully."
              : result.dryRun
                ? "Dry-run validation passed — review preview below before importing."
                : "Data validation completed."}
          </p>
          {result.batchId && (
            <span className="font-mono text-xs text-muted-foreground">Batch {result.batchId}</span>
          )}
        </div>
      )}

      {result.message && !hasErrors && (
        <p className="text-xs text-muted-foreground">{result.message}</p>
      )}

      {result.datasets.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full min-w-[580px]">
            <thead className="border-b border-border">
              <tr>
                <th className={th}>Dataset</th>
                <th className={th}>Destination</th>
                <th className={`${th} text-right`}>Total rows</th>
                <th className={`${th} text-right`}>Accepted</th>
                <th className={`${th} text-right`}>Rejected</th>
                <th className={th}>Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {result.datasets.map((d) => (
                <tr key={d.dataset}>
                  <td className={`${td} font-medium`}>{d.dataset}</td>
                  <td className={`${td} font-mono text-xs text-muted-foreground`}>
                    {d.destinationTable ?? d.datasetKind ?? "—"}
                  </td>
                  <td className={`${td} text-right font-mono`}>{d.totalRows}</td>
                  <td className={`${td} text-right font-mono`}>{d.accepted}</td>
                  <td
                    className={`${td} text-right font-mono ${d.rejected > 0 ? "text-destructive" : ""}`}
                  >
                    {d.rejected}
                  </td>
                  <td className={`${td} ${d.rejected > 0 ? "text-destructive" : ""}`}>
                    {d.status}
                    {d.warnings && d.warnings > 0 ? ` (${d.warnings} warn)` : ""}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {result.warningsSample && result.warningsSample.length > 0 && (
        <div className="rounded-xl border border-border bg-surface p-4 space-y-2">
          <p className="text-xs font-medium text-foreground">Warnings ({warningsCount})</p>
          <ul className="space-y-1 text-xs text-muted-foreground">
            {result.warningsSample.slice(0, 10).map((w, idx) => (
              <li key={idx}>
                <span className="font-mono text-foreground">{w.sourceSheet}</span>
                {w.sourceRowNumber ? ` row ${w.sourceRowNumber}` : ""}: {w.description}
              </li>
            ))}
          </ul>
        </div>
      )}

      {previewDatasets.map((ds) => {
        const cols = (ds.previewColumns ?? []).slice(0, 8);
        const rows = ds.previewRows ?? [];
        return (
          <div key={`preview-${ds.dataset}`} className="space-y-2">
            <p className="text-xs font-medium text-muted-foreground">
              Normalized preview — {ds.dataset} (first {rows.length} rows)
            </p>
            <div className="overflow-x-auto rounded-xl border border-border bg-surface">
              <table className="w-full min-w-[520px]">
                <thead className="border-b border-border">
                  <tr>
                    {cols.map((col) => (
                      <th key={col} className={`${th} font-mono`}>
                        {col}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {rows.map((row, idx) => (
                    <tr key={idx}>
                      {cols.map((col) => (
                        <td key={col} className="px-4 py-2 font-mono text-xs whitespace-nowrap">
                          {formatPreviewValue(row[col])}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        );
      })}

      {result.conflicts?.hasConflicts && (
        <p
          role="alert"
          className="rounded-xl border border-border bg-surface px-4 py-3 text-sm text-destructive"
        >
          Detected {result.conflicts.conflictCount ?? "business-key"} conflicting record(s) with
          existing database data. Commit blocked for safety.
        </p>
      )}

      {result.dryRun && result.canCommit && result.batchId && onConfirmCommit && (
        <div className="space-y-4 rounded-xl border border-border bg-surface p-4">
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="space-y-1">
              <p className="text-sm font-medium">Ready to commit to PostgreSQL</p>
              {requiresAck ? (
                <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
                  <input
                    type="checkbox"
                    checked={ackWarnings}
                    onChange={(e) => setAckWarnings(e.target.checked)}
                    disabled={committing}
                  />
                  Acknowledge {warningsCount} validation warning(s) before committing
                </label>
              ) : (
                <p className="text-xs text-muted-foreground">
                  Original file is preserved in private storage. Click to commit validated rows.
                </p>
              )}
            </div>
            <button
              type="button"
              onClick={() => onConfirmCommit(ackWarnings)}
              disabled={committing || (requiresAck && !ackWarnings)}
              className="btn-3d rounded-lg px-5 py-2.5 text-sm font-medium disabled:opacity-40"
            >
              {committing ? "Sending to Supabase..." : "Confirm & Import to Database"}
            </button>
          </div>

          {committing && (
            <div className="space-y-2 border-t border-border pt-3" aria-live="polite">
              <div className="flex items-center justify-between text-xs">
                <span className="flex items-center gap-2 font-medium text-foreground">
                  <LoaderCircle className="h-3.5 w-3.5 animate-spin" aria-hidden="true" />
                  {commitProgress?.message ?? "Starting Supabase database commit..."}
                </span>
                <span className="font-mono text-muted-foreground">
                  {commitProgress?.percent ?? 0}%
                </span>
              </div>
              <div
                className="h-1.5 overflow-hidden rounded-full bg-muted"
                role="progressbar"
                aria-valuenow={commitProgress?.percent ?? 0}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <div
                  className="h-full rounded-full bg-foreground transition-[width] duration-300"
                  style={{ width: `${commitProgress?.percent ?? 0}%` }}
                />
              </div>
              {commitLogs.length > 0 && (
                <ul className="max-h-32 overflow-y-auto space-y-1 pt-1 font-mono text-[11px] text-muted-foreground">
                  {commitLogs.map((line, i) => (
                    <li key={i}>{line}</li>
                  ))}
                </ul>
              )}
            </div>
          )}
        </div>
      )}

      {result.errors.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full min-w-[520px]">
            <thead className="border-b border-border">
              <tr>
                <th className={th}>Error description</th>
                <th className={th}>Source worksheet</th>
                <th className={`${th} text-right`}>Source row</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {result.errors.map((e, i) => (
                <tr key={i}>
                  <td className={td}>{e.description}</td>
                  <td className={`${td} text-muted-foreground`}>{e.worksheet}</td>
                  <td className={`${td} text-right font-mono`}>{e.row}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

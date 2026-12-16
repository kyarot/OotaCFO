import { Check, CircleAlert, Download } from "lucide-react";
import { buildErrorReportCsv, type ImportResult } from "@/lib/import-service";

const th = "px-4 py-2.5 text-left text-xs font-medium text-muted-foreground";
const td = "px-4 py-3 text-sm";

export function ValidationSummary({ result }: { result: ImportResult }) {
  const rejected = result.datasets.reduce((n, d) => n + d.rejected, 0) || result.errors.length;
  const hasErrors = rejected > 0;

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
            {rejected} {rejected === 1 ? "row was" : "rows were"} rejected during validation.
          </p>
          <button
            type="button"
            onClick={downloadReport}
            className="btn-3d-light inline-flex items-center justify-center gap-2 rounded-lg px-3 py-1.5 text-sm font-medium"
          >
            <Download className="h-4 w-4" aria-hidden="true" />
            Download error report
          </button>
        </div>
      ) : (
        <p className="flex items-center gap-2 text-sm font-medium">
          <span className="flex h-4 w-4 items-center justify-center rounded-full bg-foreground">
            <Check className="h-2.5 w-2.5 text-background" strokeWidth={3} aria-hidden="true" />
          </span>
          Data validation completed.
        </p>
      )}

      {result.datasets.length > 0 && (
        <div className="overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full min-w-[520px]">
            <thead className="border-b border-border">
              <tr>
                <th className={th}>Dataset</th>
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
                  <td className={`${td} text-right font-mono`}>{d.totalRows}</td>
                  <td className={`${td} text-right font-mono`}>{d.accepted}</td>
                  <td
                    className={`${td} text-right font-mono ${d.rejected > 0 ? "text-destructive" : ""}`}
                  >
                    {d.rejected}
                  </td>
                  <td className={`${td} ${d.rejected > 0 ? "text-destructive" : ""}`}>
                    {d.status}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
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

import type { ImportHistoryItem } from "@/lib/import-service";

// Sample rows for offline preview mode only.
const SAMPLE_HISTORY = [
  {
    file: "oota_financials_fy26.xlsx",
    date: "12 Dec 2026",
    period: "Apr – Nov 2026",
    records: "3,154",
    status: "Validated",
  },
  {
    file: "bank_transactions_nov.csv",
    date: "04 Dec 2026",
    period: "Nov 2026",
    records: "412",
    status: "Validated",
  },
  {
    file: "purchase_invoices_oct.csv",
    date: "06 Nov 2026",
    period: "Oct 2026",
    records: "187",
    status: "3 rejected",
  },
];

const th = "px-4 py-2.5 text-left text-xs font-medium text-muted-foreground";
const td = "px-4 py-3 text-sm";

function formatTimestamp(iso: string): string {
  const dt = new Date(iso);
  if (Number.isNaN(dt.getTime())) return iso;
  return dt.toLocaleString(undefined, {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function ImportHistory({
  connected = false,
  hasAdminKey = false,
  items = [],
  loading = false,
  error = null,
  onRefresh,
}: {
  connected?: boolean;
  hasAdminKey?: boolean;
  items?: ImportHistoryItem[];
  loading?: boolean;
  error?: string | null;
  onRefresh?: () => void;
}) {
  if (!connected) {
    return (
      <section>
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-medium">Recent imports</h2>
          <span className="rounded-md border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground">
            Sample data
          </span>
        </div>
        <div className="mt-3 overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full min-w-[640px]">
            <thead className="border-b border-border">
              <tr>
                <th className={th}>Filename</th>
                <th className={th}>Upload date</th>
                <th className={th}>Dataset period</th>
                <th className={`${th} text-right`}>Total records</th>
                <th className={th}>Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {SAMPLE_HISTORY.map((r) => (
                <tr key={r.file}>
                  <td className={`${td} font-medium`}>{r.file}</td>
                  <td className={`${td} text-muted-foreground`}>{r.date}</td>
                  <td className={`${td} text-muted-foreground`}>{r.period}</td>
                  <td className={`${td} text-right font-mono`}>{r.records}</td>
                  <td className={td}>{r.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    );
  }

  return (
    <section>
      <div className="flex items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2 className="text-sm font-medium">Recent imports</h2>
          <span className="rounded-md border border-border px-1.5 py-0.5 text-[11px] text-muted-foreground">
            Live database
          </span>
        </div>
        {hasAdminKey && onRefresh && (
          <button
            type="button"
            onClick={onRefresh}
            disabled={loading}
            className="btn-3d-light rounded-lg px-3 py-1.5 text-xs font-medium disabled:opacity-40"
          >
            {loading ? "Loading..." : "Refresh history"}
          </button>
        )}
      </div>

      {error && (
        <p role="alert" className="mt-3 text-xs text-destructive">
          {error}
        </p>
      )}

      {!hasAdminKey ? (
        <p className="mt-3 rounded-xl border border-border bg-surface px-4 py-4 text-sm text-muted-foreground">
          Enter your Admin Access Key above to inspect recent import batches.
        </p>
      ) : items.length === 0 ? (
        <p className="mt-3 rounded-xl border border-border bg-surface px-4 py-4 text-sm text-muted-foreground">
          No import batches recorded yet for this tenant.
        </p>
      ) : (
        <div className="mt-3 overflow-x-auto rounded-xl border border-border bg-surface">
          <table className="w-full min-w-[640px]">
            <thead className="border-b border-border">
              <tr>
                <th className={th}>Files</th>
                <th className={th}>Timestamp</th>
                <th className={th}>Dataset</th>
                <th className={`${th} text-right`}>Accepted / Total</th>
                <th className={th}>Status</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-border">
              {items.map((item) => (
                <tr key={item.batchId}>
                  <td className={`${td} font-medium`}>
                    {item.fileNames.length > 0
                      ? item.fileNames.join(", ")
                      : `${item.totalFiles} file(s)`}
                  </td>
                  <td className={`${td} text-muted-foreground`}>
                    {formatTimestamp(item.createdAt)}
                  </td>
                  <td className={`${td} text-muted-foreground`}>
                    {item.datasetType} ({item.mode})
                  </td>
                  <td className={`${td} text-right font-mono`}>
                    {item.acceptedRows} / {item.totalRows}
                  </td>
                  <td
                    className={`${td} ${item.status.includes("failed") ? "text-destructive" : ""}`}
                  >
                    {item.status}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

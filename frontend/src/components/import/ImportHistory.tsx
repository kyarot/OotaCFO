// Sample rows for layout only. Replace with a history request once the backend exists.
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

export function ImportHistory() {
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

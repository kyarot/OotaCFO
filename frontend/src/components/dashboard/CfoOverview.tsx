import { RefreshCw } from "lucide-react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import {
  formatCompactInr,
  formatInr,
  type CfoOverviewResponse,
  type OutletSalesRow,
} from "@/lib/analytics-service";

interface CfoOverviewProps {
  data: CfoOverviewResponse | null;
  loading: boolean;
  error: string | null;
  hasAdminKey: boolean;
  connected: boolean;
  dateFrom: string;
  dateTo: string;
  onDateFromChange: (value: string) => void;
  onDateToChange: (value: string) => void;
  onRefresh: () => void;
  onResetDates: () => void;
}

export function CfoOverview({
  data,
  loading,
  error,
  hasAdminKey,
  connected,
  dateFrom,
  dateTo,
  onDateFromChange,
  onDateToChange,
  onRefresh,
  onResetDates,
}: CfoOverviewProps) {
  return (
    <section className="space-y-6" aria-label="CFO Financial Overview">
      <div className="flex flex-col gap-4 rounded-xl border border-border bg-surface p-5 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 className="text-lg font-semibold tracking-tight">Financial Overview</h2>
          <p className="mt-1 text-xs text-muted-foreground">
            {data?.coverage.minDate && data?.coverage.maxDate
              ? `Committed dataset coverage: ${data.coverage.minDate} to ${data.coverage.maxDate} (${data.coverage.dailySalesRows.toLocaleString("en-IN")} daily sales rows)`
              : "Deterministic KPIs computed directly from Supabase PostgreSQL."}
          </p>
        </div>

        <div className="flex flex-wrap items-end gap-2.5">
          <div>
            <label htmlFor="overview-date-from" className="block text-[11px] text-muted-foreground">
              From
            </label>
            <input
              id="overview-date-from"
              type="date"
              value={dateFrom}
              onChange={(e) => onDateFromChange(e.target.value)}
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:border-foreground"
            />
          </div>
          <div>
            <label htmlFor="overview-date-to" className="block text-[11px] text-muted-foreground">
              To
            </label>
            <input
              id="overview-date-to"
              type="date"
              value={dateTo}
              onChange={(e) => onDateToChange(e.target.value)}
              className="rounded-lg border border-border bg-background px-2.5 py-1.5 text-xs outline-none focus:border-foreground"
            />
          </div>
          {(dateFrom || dateTo) && (
            <button
              type="button"
              onClick={onResetDates}
              className="rounded-lg border border-border px-3 py-1.5 text-xs text-muted-foreground hover:text-foreground"
            >
              All dates
            </button>
          )}
          <button
            type="button"
            onClick={onRefresh}
            disabled={!connected || !hasAdminKey || loading}
            className="btn-3d-light inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium disabled:opacity-40"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            {loading ? "Loading..." : "Refresh overview"}
          </button>
        </div>
      </div>

      {!connected && (
        <p className="rounded-xl border border-border bg-surface px-4 py-3 text-sm text-muted-foreground">
          Configure <code className="font-mono text-xs">VITE_API_BASE_URL</code> to view live
          financial analytics from Supabase.
        </p>
      )}

      {connected && !hasAdminKey && (
        <p className="rounded-xl border border-border bg-surface px-4 py-3 text-sm text-muted-foreground">
          Enter your Admin Access Key above to load the live financial overview.
        </p>
      )}

      {error && (
        <p
          role="alert"
          className="rounded-xl border border-destructive/40 bg-surface px-4 py-3 text-sm text-destructive"
        >
          {error}
        </p>
      )}

      {data && (
        <>
          <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            <div className="rounded-xl border border-border bg-surface p-5">
              <p className="text-xs font-medium text-muted-foreground">Net POS Sales</p>
              <p className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">
                {formatInr(data.kpis.totalNetSales)}
              </p>
              <p className="mt-1 text-xs text-muted-foreground tabular-nums">
                {data.kpis.totalOrders.toLocaleString("en-IN")} total orders
              </p>
            </div>

            <div className="rounded-xl border border-border bg-surface p-5">
              <p className="text-xs font-medium text-muted-foreground">AOV (Excl. Catering)</p>
              <p className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">
                {formatInr(data.kpis.averageOrderValueExclCatering)}
              </p>
              <p className="mt-1 text-xs text-muted-foreground tabular-nums">
                Gross sales: {formatInr(data.kpis.totalGrossSales)}
              </p>
            </div>

            <div className="rounded-xl border border-border bg-surface p-5">
              <p className="text-xs font-medium text-muted-foreground">Bank Closing Balance</p>
              <p className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">
                {formatInr(data.kpis.bankClosingBalance)}
              </p>
              <p className="mt-1 text-xs text-muted-foreground">
                {data.kpis.bankBalanceAsOf
                  ? `As of ${data.kpis.bankBalanceAsOf}`
                  : "No bank statement rows yet"}
              </p>
            </div>

            <div className="rounded-xl border border-border bg-surface p-5">
              <p className="text-xs font-medium text-muted-foreground">Overdue Payables</p>
              <p className="mt-2 text-2xl font-semibold tracking-tight tabular-nums">
                {formatInr(data.kpis.totalVendorOverdue)}
              </p>
              <p className="mt-1 text-xs text-muted-foreground tabular-nums">
                Aggregator gap: {formatInr(data.kpis.aggregatorTotalGap)} •{" "}
                {data.kpis.pendingAllocationReviews} review(s)
              </p>
            </div>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <div className="rounded-xl border border-border bg-surface p-5">
              <h3 className="text-sm font-semibold">Net Sales by Outlet</h3>
              <p className="mt-0.5 text-xs text-muted-foreground">
                Commercial dining & delivery outlets (INR)
              </p>
              <div className="mt-4 h-64 w-full">
                {data.salesByOutlet.length > 0 ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={data.salesByOutlet}
                      margin={{ top: 8, right: 8, left: 4, bottom: 24 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#e4e4e7" />
                      <XAxis dataKey="outlet_code" tick={{ fontSize: 11 }} interval={0} />
                      <YAxis
                        tickFormatter={(v: number) => formatCompactInr(v)}
                        tick={{ fontSize: 11 }}
                        width={56}
                      />
                      <Tooltip
                        formatter={(value: unknown) => [formatInr(Number(value || 0)), "Net sales"]}
                        labelFormatter={(
                          label: unknown,
                          payload: readonly { payload?: OutletSalesRow }[],
                        ) => {
                          const row = payload[0]?.payload;
                          return row ? `${row.outlet_name} (${row.outlet_code})` : String(label);
                        }}
                      />
                      <Bar dataKey="net_sales" fill="#18181b" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                    No outlet sales data matched this range.
                  </div>
                )}
              </div>
            </div>

            <div className="rounded-xl border border-border bg-surface p-5">
              <h3 className="text-sm font-semibold">Net Sales by Channel</h3>
              <p className="mt-0.5 text-xs text-muted-foreground">
                Dine-in, Takeaway, Swiggy, Zomato & Catering breakdown
              </p>
              <div className="mt-4 h-64 w-full">
                {data.salesByChannel.length > 0 ? (
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart
                      data={data.salesByChannel}
                      margin={{ top: 8, right: 8, left: 4, bottom: 24 }}
                    >
                      <CartesianGrid strokeDasharray="3 3" stroke="#e4e4e7" />
                      <XAxis dataKey="channel" tick={{ fontSize: 11 }} interval={0} />
                      <YAxis
                        tickFormatter={(v: number) => formatCompactInr(v)}
                        tick={{ fontSize: 11 }}
                        width={56}
                      />
                      <Tooltip
                        formatter={(value: unknown) => [formatInr(Number(value || 0)), "Net sales"]}
                      />
                      <Bar dataKey="net_sales" fill="#3f3f46" radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                ) : (
                  <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
                    No channel sales data matched this range.
                  </div>
                )}
              </div>
            </div>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <div className="rounded-xl border border-border bg-surface p-5">
              <h3 className="text-sm font-semibold">Top Overdue Vendors</h3>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-border text-muted-foreground">
                      <th className="pb-2 font-medium">Vendor</th>
                      <th className="pb-2 text-right font-medium">Overdue</th>
                      <th className="pb-2 text-right font-medium">Outstanding</th>
                      <th className="pb-2 text-right font-medium">Age</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.topOverdueVendors.length > 0 ? (
                      data.topOverdueVendors.map((v) => (
                        <tr key={v.vendor_id}>
                          <td className="py-2 pr-2 font-medium">{v.vendor_name}</td>
                          <td className="py-2 text-right tabular-nums">
                            {formatInr(v.overdue_amount)}
                          </td>
                          <td className="py-2 text-right text-muted-foreground tabular-nums">
                            {formatInr(v.outstanding_amount)}
                          </td>
                          <td className="py-2 text-right text-muted-foreground tabular-nums">
                            {v.oldest_overdue_days}d
                          </td>
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td colSpan={4} className="py-4 text-center text-muted-foreground">
                          No overdue vendors found.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>

            <div className="rounded-xl border border-border bg-surface p-5">
              <h3 className="text-sm font-semibold">Aggregator Settlement Gaps</h3>
              <p className="mt-0.5 text-xs text-muted-foreground tabular-nums">
                Short received: {formatInr(data.kpis.aggregatorShortReceived)} • Overdue not
                received: {formatInr(data.kpis.aggregatorOverdueNotReceived)}
              </p>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead>
                    <tr className="border-b border-border text-muted-foreground">
                      <th className="pb-2 font-medium">Outlet</th>
                      <th className="pb-2 font-medium">Platform</th>
                      <th className="pb-2 text-right font-medium">Expected</th>
                      <th className="pb-2 text-right font-medium">Gap</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border/60">
                    {data.aggregatorGaps.length > 0 ? (
                      data.aggregatorGaps.map((g, idx) => (
                        <tr
                          key={`${g.outlet_code ?? g.outlet_name ?? "all"}-${g.aggregator}-${idx}`}
                        >
                          <td className="py-2 pr-2 font-medium">
                            {g.outlet_name ?? g.outlet_code ?? "Outlet"}
                          </td>
                          <td className="py-2">{g.aggregator}</td>
                          <td className="py-2 text-right tabular-nums">
                            {formatInr(g.expected_payout)}
                          </td>
                          <td className="py-2 text-right font-medium tabular-nums">
                            {formatInr(g.gap_amount)}
                          </td>
                        </tr>
                      ))
                    ) : (
                      <tr>
                        <td colSpan={4} className="py-4 text-center text-muted-foreground">
                          No aggregator settlement gaps matched this range.
                        </td>
                      </tr>
                    )}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </>
      )}
    </section>
  );
}

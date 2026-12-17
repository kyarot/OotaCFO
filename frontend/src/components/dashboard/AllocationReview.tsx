import { Check, RefreshCw, X } from "lucide-react";
import { formatInr, type PaymentAllocationItem } from "@/lib/analytics-service";

interface AllocationReviewProps {
  items: PaymentAllocationItem[];
  statusFilter: "proposed_needs_review" | "confirmed" | "rejected" | "all";
  loading: boolean;
  error: string | null;
  busyId: string | null;
  connected: boolean;
  hasAdminKey: boolean;
  onStatusFilterChange: (value: "proposed_needs_review" | "confirmed" | "rejected" | "all") => void;
  onRefresh: () => void;
  onDecide: (allocationId: string, decision: "confirmed" | "rejected") => void;
}

const STATUS_BADGE: Record<string, string> = {
  proposed_needs_review: "border-amber-500/40 bg-amber-500/10 text-amber-800",
  confirmed: "border-emerald-600/40 bg-emerald-600/10 text-emerald-800",
  rejected: "border-destructive/40 bg-destructive/10 text-destructive",
};

const STATUS_LABEL: Record<string, string> = {
  proposed_needs_review: "Needs Review",
  confirmed: "Confirmed",
  rejected: "Rejected",
};

export function AllocationReview({
  items,
  statusFilter,
  loading,
  error,
  busyId,
  connected,
  hasAdminKey,
  onStatusFilterChange,
  onRefresh,
  onDecide,
}: AllocationReviewProps) {
  return (
    <section className="space-y-4" aria-label="Vendor Payment Allocation Review">
      <div className="flex flex-col gap-3 rounded-xl border border-border bg-surface p-5 sm:flex-row sm:items-center sm:justify-between">
        <div>
          <h2 className="text-lg font-semibold tracking-tight">Payment Allocation Review</h2>
          <p className="mt-1 text-xs text-muted-foreground">
            Ambiguous bank-debit to purchase-invoice matches require explicit administrator approval
            before reconciliation is marked confirmed.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <select
            aria-label="Filter allocation status"
            value={statusFilter}
            onChange={(e) =>
              onStatusFilterChange(
                e.target.value as "proposed_needs_review" | "confirmed" | "rejected" | "all",
              )
            }
            className="rounded-lg border border-border bg-background px-3 py-1.5 text-xs outline-none focus:border-foreground"
          >
            <option value="proposed_needs_review">Needs Review</option>
            <option value="confirmed">Confirmed</option>
            <option value="rejected">Rejected</option>
            <option value="all">All Matches</option>
          </select>

          <button
            type="button"
            onClick={onRefresh}
            disabled={!connected || !hasAdminKey || loading}
            className="btn-3d-light inline-flex items-center gap-1.5 rounded-lg px-3.5 py-1.5 text-xs font-medium disabled:opacity-40"
          >
            <RefreshCw className={`h-3.5 w-3.5 ${loading ? "animate-spin" : ""}`} />
            Refresh
          </button>
        </div>
      </div>

      {error && (
        <p
          role="alert"
          className="rounded-xl border border-destructive/40 bg-surface px-4 py-3 text-sm text-destructive"
        >
          {error}
        </p>
      )}

      {connected && hasAdminKey && !loading && items.length === 0 && (
        <div className="rounded-xl border border-border bg-surface px-5 py-8 text-center text-sm text-muted-foreground">
          No payment allocations found for filter{" "}
          <span className="font-medium">{statusFilter}</span>.
        </div>
      )}

      <div className="space-y-3">
        {items.map((item) => {
          const isBusy = busyId === item.allocationId;
          const badgeCls =
            STATUS_BADGE[item.matchingStatus] ?? "border-border bg-background text-foreground";
          const badgeLabel = STATUS_LABEL[item.matchingStatus] ?? item.matchingStatus;

          return (
            <div
              key={item.allocationId}
              className="rounded-xl border border-border bg-surface p-5 transition-colors"
            >
              <div className="flex flex-col gap-3 sm:flex-row sm:items-start sm:justify-between">
                <div className="space-y-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-semibold">{item.purchaseInvoice.vendorName}</span>
                    <span className="font-mono text-xs text-muted-foreground">
                      {item.purchaseInvoice.vendorId}
                    </span>
                    <span
                      className={`rounded-full border px-2 py-0.5 text-[11px] font-medium ${badgeCls}`}
                    >
                      {badgeLabel}
                    </span>
                  </div>
                  <p className="text-xs text-muted-foreground">
                    Invoice{" "}
                    <span className="font-mono text-foreground">
                      {item.purchaseInvoice.vendorInvoiceNo}
                    </span>{" "}
                    • Due {item.purchaseInvoice.dueDate} • Total{" "}
                    {formatInr(item.purchaseInvoice.invoiceTotal)} • Balance due{" "}
                    {formatInr(item.purchaseInvoice.balanceDue)}
                  </p>
                </div>

                <div className="text-left sm:text-right">
                  <p className="text-sm font-semibold tabular-nums">
                    {formatInr(item.allocatedAmount)}
                  </p>
                  <p className="text-[11px] text-muted-foreground">
                    Method: <span className="font-mono">{item.matchingMethod}</span>
                  </p>
                </div>
              </div>

              <div className="mt-3 rounded-lg border border-border/70 bg-background px-3.5 py-2.5 text-xs">
                <p className="font-medium text-foreground">
                  Bank Debit ({item.bankTransaction.txnDate}):{" "}
                  {formatInr(item.bankTransaction.withdrawalDr)}
                  {item.bankTransaction.refNo ? ` • Ref ${item.bankTransaction.refNo}` : ""}
                </p>
                <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                  {item.bankTransaction.narration}
                </p>
              </div>

              <div className="mt-3 flex flex-wrap items-center justify-between gap-3">
                <p className="text-[11px] text-muted-foreground">
                  {item.confirmedBy
                    ? `Reviewed by ${item.confirmedBy}${item.confirmedAt ? ` on ${item.confirmedAt.slice(0, 10)}` : ""}`
                    : "Awaiting human verification — never auto-confirmed"}
                </p>

                {item.matchingStatus === "proposed_needs_review" && (
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => onDecide(item.allocationId, "rejected")}
                      className="inline-flex items-center gap-1 rounded-lg border border-border px-3 py-1.5 text-xs font-medium text-muted-foreground hover:border-destructive/60 hover:text-destructive disabled:opacity-40"
                    >
                      <X className="h-3.5 w-3.5" />
                      Reject
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => onDecide(item.allocationId, "confirmed")}
                      className="btn-3d inline-flex items-center gap-1 rounded-lg px-3.5 py-1.5 text-xs font-medium disabled:opacity-40"
                    >
                      <Check className="h-3.5 w-3.5" />
                      {isBusy ? "Saving..." : "Confirm Match"}
                    </button>
                  </div>
                )}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

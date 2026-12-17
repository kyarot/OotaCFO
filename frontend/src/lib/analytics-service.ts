// Read-only CFO analytics and payment allocation review service.
// Communicates with:
//   GET  {VITE_API_BASE_URL}/api/v1/admin/analytics/overview
//   GET  {VITE_API_BASE_URL}/api/v1/admin/reconciliation/allocations
//   POST {VITE_API_BASE_URL}/api/v1/admin/reconciliation/allocations/{id}/decision

export interface CfoOverviewKpis {
  totalNetSales: number;
  totalGrossSales: number;
  totalOrders: number;
  averageOrderValueExclCatering: number;
  bankClosingBalance: number;
  bankBalanceAsOf: string | null;
  totalVendorOutstanding: number;
  totalVendorOverdue: number;
  aggregatorTotalGap: number;
  aggregatorShortReceived: number;
  aggregatorOverdueNotReceived: number;
  pendingAllocationReviews: number;
  confirmedAllocations: number;
}

export interface OutletSalesRow {
  outlet_code: string;
  outlet_name: string;
  net_sales: number;
  gross_sales: number;
  total_orders: number;
}

export interface ChannelSalesRow {
  channel: string;
  net_sales: number;
  gross_sales: number;
  total_orders: number;
}

export interface OverdueVendorRow {
  vendor_id: string;
  vendor_name: string;
  outstanding_amount: number;
  overdue_amount: number;
  oldest_overdue_days: number;
}

export interface AggregatorGapRow {
  outlet_code?: string | undefined;
  outlet_name?: string | undefined;
  aggregator: string;
  expected_payout: number;
  received_amount: number;
  gap_amount: number;
  status_bucket?: string | undefined;
}

export interface CfoOverviewResponse {
  tenantId: string;
  appliedFilters: {
    dateFrom: string | null;
    dateTo: string | null;
  };
  coverage: {
    minDate: string | null;
    maxDate: string | null;
    dailySalesRows: number;
  };
  kpis: CfoOverviewKpis;
  salesByOutlet: OutletSalesRow[];
  salesByChannel: ChannelSalesRow[];
  topOverdueVendors: OverdueVendorRow[];
  aggregatorGaps: AggregatorGapRow[];
}

export interface PaymentAllocationItem {
  allocationId: string;
  matchingStatus: "proposed_needs_review" | "confirmed" | "rejected" | string;
  matchingMethod: string;
  allocatedAmount: number;
  evidence: Record<string, unknown>;
  confirmedBy: string | null;
  confirmedAt: string | null;
  bankTransaction: {
    id: string;
    txnDate: string;
    refNo: string | null;
    narration: string;
    withdrawalDr: number;
  };
  purchaseInvoice: {
    id: string;
    vendorId: string;
    vendorName: string;
    vendorInvoiceNo: string;
    invoiceDate: string | null;
    dueDate: string;
    invoiceTotal: number;
    balanceDue: number;
    paymentStatus: string;
  };
}

export interface AllocationListResponse {
  tenantId: string;
  statusFilter: string;
  count: number;
  items: PaymentAllocationItem[];
}

export interface AllocationDecisionResponse {
  allocationId: string;
  matchingStatus: string;
  confirmedBy: string | null;
  confirmedAt: string | null;
}

function getBaseUrl(): string {
  const value: unknown = import.meta.env["VITE_API_BASE_URL"];
  return typeof value === "string" ? value.trim().replace(/\/+$/, "") : "";
}

function num(v: unknown): number {
  return typeof v === "number" && Number.isFinite(v) ? v : 0;
}

function str(v: unknown): string {
  return typeof v === "string" ? v : "";
}

function extractApiErrorMessage(rawText: string, status: number): string {
  try {
    const parsed = JSON.parse(rawText) as Record<string, unknown>;
    const errObj = parsed["error"];
    if (errObj && typeof errObj === "object") {
      const msg = (errObj as Record<string, unknown>)["message"];
      if (typeof msg === "string" && msg.trim()) return `${msg} (${status})`;
    }
    const detail = parsed["detail"];
    if (typeof detail === "string" && detail.trim()) return `${detail} (${status})`;
  } catch {
    // ignore parse failure
  }
  return `The analytics service responded with an error (${status}).`;
}

export function formatInr(amount: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(amount);
}

export function formatCompactInr(amount: number): string {
  if (Math.abs(amount) >= 100000) {
    return `₹${(amount / 100000).toFixed(1)}L`;
  }
  if (Math.abs(amount) >= 1000) {
    return `₹${(amount / 1000).toFixed(0)}k`;
  }
  return `₹${amount.toFixed(0)}`;
}

export async function fetchCfoOverview(args: {
  adminKey: string;
  tenantId?: string | undefined;
  dateFrom?: string | undefined;
  dateTo?: string | undefined;
}): Promise<CfoOverviewResponse> {
  const base = getBaseUrl();
  if (!base) throw new Error("Backend is not connected.");

  const params = new URLSearchParams();
  if (args.dateFrom?.trim()) params.set("date_from", args.dateFrom.trim());
  if (args.dateTo?.trim()) params.set("date_to", args.dateTo.trim());
  const qs = params.toString();
  const url = `${base}/api/v1/admin/analytics/overview${qs ? `?${qs}` : ""}`;

  const headers: Record<string, string> = {
    Authorization: `Bearer ${args.adminKey.trim()}`,
  };
  if (args.tenantId?.trim()) headers["X-Tenant-ID"] = args.tenantId.trim();

  const resp = await fetch(url, { headers });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(extractApiErrorMessage(text, resp.status));
  }

  const raw = (await resp.json()) as Record<string, unknown>;
  const kpisRaw = (raw["kpis"] ?? {}) as Record<string, unknown>;
  const filtersRaw = (raw["applied_filters"] ?? {}) as Record<string, unknown>;
  const covRaw = (raw["coverage"] ?? {}) as Record<string, unknown>;

  return {
    tenantId: str(raw["tenant_id"]),
    appliedFilters: {
      dateFrom: typeof filtersRaw["date_from"] === "string" ? filtersRaw["date_from"] : null,
      dateTo: typeof filtersRaw["date_to"] === "string" ? filtersRaw["date_to"] : null,
    },
    coverage: {
      minDate: typeof covRaw["min_date"] === "string" ? covRaw["min_date"] : null,
      maxDate: typeof covRaw["max_date"] === "string" ? covRaw["max_date"] : null,
      dailySalesRows: num(covRaw["daily_sales_rows"]),
    },
    kpis: {
      totalNetSales: num(kpisRaw["total_net_sales"]),
      totalGrossSales: num(kpisRaw["total_gross_sales"]),
      totalOrders: num(kpisRaw["total_orders"]),
      averageOrderValueExclCatering: num(kpisRaw["average_order_value_excl_catering"]),
      bankClosingBalance: num(kpisRaw["bank_closing_balance"]),
      bankBalanceAsOf:
        typeof kpisRaw["bank_balance_as_of"] === "string" ? kpisRaw["bank_balance_as_of"] : null,
      totalVendorOutstanding: num(kpisRaw["total_vendor_outstanding"]),
      totalVendorOverdue: num(kpisRaw["total_vendor_overdue"]),
      aggregatorTotalGap: num(kpisRaw["aggregator_total_gap"]),
      aggregatorShortReceived: num(kpisRaw["aggregator_short_received"]),
      aggregatorOverdueNotReceived: num(kpisRaw["aggregator_overdue_not_received"]),
      pendingAllocationReviews: num(kpisRaw["pending_allocation_reviews"]),
      confirmedAllocations: num(kpisRaw["confirmed_allocations"]),
    },
    salesByOutlet: Array.isArray(raw["sales_by_outlet"])
      ? (raw["sales_by_outlet"] as OutletSalesRow[])
      : [],
    salesByChannel: Array.isArray(raw["sales_by_channel"])
      ? (raw["sales_by_channel"] as ChannelSalesRow[])
      : [],
    topOverdueVendors: Array.isArray(raw["top_overdue_vendors"])
      ? (raw["top_overdue_vendors"] as OverdueVendorRow[])
      : [],
    aggregatorGaps: Array.isArray(raw["aggregator_gaps"])
      ? (raw["aggregator_gaps"] as AggregatorGapRow[])
      : [],
  };
}

export async function fetchPaymentAllocations(args: {
  adminKey: string;
  tenantId?: string | undefined;
  status?: "proposed_needs_review" | "confirmed" | "rejected" | "all" | undefined;
}): Promise<AllocationListResponse> {
  const base = getBaseUrl();
  if (!base) throw new Error("Backend is not connected.");

  const params = new URLSearchParams();
  if (args.status) params.set("status", args.status);
  const url = `${base}/api/v1/admin/reconciliation/allocations?${params.toString()}`;

  const headers: Record<string, string> = {
    Authorization: `Bearer ${args.adminKey.trim()}`,
  };
  if (args.tenantId?.trim()) headers["X-Tenant-ID"] = args.tenantId.trim();

  const resp = await fetch(url, { headers });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(extractApiErrorMessage(text, resp.status));
  }

  const raw = (await resp.json()) as Record<string, unknown>;
  const rawItems = Array.isArray(raw["items"]) ? (raw["items"] as Record<string, unknown>[]) : [];

  return {
    tenantId: str(raw["tenant_id"]),
    statusFilter: str(raw["status_filter"]),
    count: num(raw["count"]),
    items: rawItems.map((item) => {
      const bank = (item["bank_transaction"] ?? {}) as Record<string, unknown>;
      const inv = (item["purchase_invoice"] ?? {}) as Record<string, unknown>;
      return {
        allocationId: str(item["allocation_id"]),
        matchingStatus: str(item["matching_status"]),
        matchingMethod: str(item["matching_method"]),
        allocatedAmount: num(item["allocated_amount"]),
        evidence:
          item["evidence"] && typeof item["evidence"] === "object"
            ? (item["evidence"] as Record<string, unknown>)
            : {},
        confirmedBy: typeof item["confirmed_by"] === "string" ? item["confirmed_by"] : null,
        confirmedAt: typeof item["confirmed_at"] === "string" ? item["confirmed_at"] : null,
        bankTransaction: {
          id: str(bank["id"]),
          txnDate: str(bank["txn_date"]),
          refNo: typeof bank["ref_no"] === "string" ? bank["ref_no"] : null,
          narration: str(bank["narration"]),
          withdrawalDr: num(bank["withdrawal_dr"]),
        },
        purchaseInvoice: {
          id: str(inv["id"]),
          vendorId: str(inv["vendor_id"]),
          vendorName: str(inv["vendor_name"]),
          vendorInvoiceNo: str(inv["vendor_invoice_no"]),
          invoiceDate: typeof inv["invoice_date"] === "string" ? inv["invoice_date"] : null,
          dueDate: str(inv["due_date"]),
          invoiceTotal: num(inv["invoice_total"]),
          balanceDue: num(inv["balance_due"]),
          paymentStatus: str(inv["payment_status"]),
        },
      };
    }),
  };
}

export async function decidePaymentAllocation(args: {
  allocationId: string;
  decision: "confirmed" | "rejected";
  note?: string | undefined;
  adminKey: string;
  tenantId?: string | undefined;
}): Promise<AllocationDecisionResponse> {
  const base = getBaseUrl();
  if (!base) throw new Error("Backend is not connected.");

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Authorization: `Bearer ${args.adminKey.trim()}`,
  };
  if (args.tenantId?.trim()) headers["X-Tenant-ID"] = args.tenantId.trim();

  const url = `${base}/api/v1/admin/reconciliation/allocations/${encodeURIComponent(args.allocationId)}/decision`;
  const resp = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify({
      decision: args.decision,
      ...(args.note?.trim() ? { note: args.note.trim() } : {}),
    }),
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(extractApiErrorMessage(text, resp.status));
  }

  const raw = (await resp.json()) as Record<string, unknown>;
  return {
    allocationId: str(raw["allocation_id"]),
    matchingStatus: str(raw["matching_status"]),
    confirmedBy: typeof raw["confirmed_by"] === "string" ? raw["confirmed_by"] : null,
    confirmedAt: typeof raw["confirmed_at"] === "string" ? raw["confirmed_at"] : null,
  };
}

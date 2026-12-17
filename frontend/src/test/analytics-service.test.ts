import { afterEach, describe, expect, it, vi } from "vitest";
import {
  decidePaymentAllocation,
  fetchCfoOverview,
  fetchPaymentAllocations,
  formatInr,
} from "@/lib/analytics-service";

describe("analytics-service", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("formats Indian Rupee amounts with Indian grouping", () => {
    expect(formatInr(14588351)).toBe("₹1,45,88,351.00");
    expect(formatInr(449.46)).toBe("₹449.46");
  });

  it("fetches CFO overview KPIs with Authorization header and date params", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:8000");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      json: async () => ({
        tenant_id: "t-1",
        applied_filters: { date_from: "2026-10-01", date_to: "2026-10-31" },
        coverage: { min_date: "2026-09-01", max_date: "2026-11-30", daily_sales_rows: 2946 },
        kpis: {
          total_net_sales: 16375119,
          total_gross_sales: 17000000,
          total_orders: 33610,
          average_order_value_excl_catering: 452.68,
          bank_closing_balance: 5400000,
          bank_balance_as_of: "2026-11-30",
          total_vendor_outstanding: 4211215.5,
          total_vendor_overdue: 1860082.7,
          aggregator_total_gap: 56361.85,
          aggregator_short_received: 1200,
          aggregator_overdue_not_received: 55161.85,
          pending_allocation_reviews: 4,
          confirmed_allocations: 12,
        },
        sales_by_outlet: [],
        sales_by_channel: [],
        top_overdue_vendors: [],
        aggregator_gaps: [],
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const res = await fetchCfoOverview({
      adminKey: "secret-key",
      dateFrom: "2026-10-01",
      dateTo: "2026-10-31",
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/v1/admin/analytics/overview?date_from=2026-10-01&date_to=2026-10-31",
      expect.objectContaining({
        headers: expect.objectContaining({ Authorization: "Bearer secret-key" }),
      }),
    );
    expect(res.kpis.averageOrderValueExclCatering).toBe(452.68);
    expect(res.kpis.pendingAllocationReviews).toBe(4);
  });

  it("lists payment allocations and posts confirm/reject decisions", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:8000");
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          tenant_id: "t-1",
          status_filter: "proposed_needs_review",
          count: 1,
          items: [
            {
              allocation_id: "alloc-1",
              matching_status: "proposed_needs_review",
              matching_method: "fuzzy_amount_date",
              allocated_amount: 12000,
              evidence: {},
              confirmed_by: null,
              confirmed_at: null,
              bank_transaction: {
                id: "b-1",
                txn_date: "2026-11-28",
                ref_no: "UTR1",
                narration: "NEFT VENDOR",
                withdrawal_dr: 12000,
              },
              purchase_invoice: {
                id: "inv-1",
                vendor_id: "V001",
                vendor_name: "Amma Meat",
                vendor_invoice_no: "INV-1",
                invoice_date: "2026-11-10",
                due_date: "2026-11-17",
                invoice_total: 12000,
                balance_due: 12000,
                payment_status: "Overdue",
              },
            },
          ],
        }),
      })
      .mockResolvedValueOnce({
        ok: true,
        json: async () => ({
          allocation_id: "alloc-1",
          matching_status: "confirmed",
          confirmed_by: "admin_ui",
          confirmed_at: "2026-12-17T00:00:00+00:00",
        }),
      });
    vi.stubGlobal("fetch", fetchMock);

    const list = await fetchPaymentAllocations({ adminKey: "secret-key" });
    expect(list.count).toBe(1);
    expect(list.items[0]?.purchaseInvoice.vendorName).toBe("Amma Meat");

    const decision = await decidePaymentAllocation({
      allocationId: "alloc-1",
      decision: "confirmed",
      adminKey: "secret-key",
    });
    expect(decision.matchingStatus).toBe("confirmed");
    expect(decision.confirmedBy).toBe("admin_ui");
  });
});

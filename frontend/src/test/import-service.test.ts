import { afterEach, describe, expect, it, vi } from "vitest";
import { DATASET_TYPES } from "@/lib/import-files";
import { buildErrorReportCsv, commitImport, fetchImportHistory } from "@/lib/import-service";

describe("import-service and dataset types", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.unstubAllEnvs();
  });

  it("includes Outlets and Bank Accounts alongside all CSV dataset types", () => {
    expect(DATASET_TYPES).toContain("Outlets");
    expect(DATASET_TYPES).toContain("Bank Accounts");
    expect(DATASET_TYPES).toContain("Daily Sales");
    expect(DATASET_TYPES).toContain("Vendor Master");
  });

  it("formats error report CSV cleanly with quotes escaped", () => {
    const csv = buildErrorReportCsv([
      { worksheet: "Daily sales", row: 12, description: 'Invalid "Net sales"' },
    ]);
    expect(csv).toBe(
      'Source worksheet,Source row,Error description\n"Daily sales",12,"Invalid ""Net sales"""',
    );
  });

  it("calls explicit commit endpoint with Authorization header", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:8000");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      text: async () =>
        JSON.stringify({
          batch_id: "b-1",
          status: "completed",
          dry_run: false,
          can_commit: false,
          requires_warning_acknowledgement: false,
          datasets: [
            {
              dataset: "outlets.csv",
              dataset_kind: "outlets",
              destination_table: "outlets (+ cost_centers)",
              total_rows: 2,
              accepted: 2,
              rejected: 0,
              status: "passed",
            },
          ],
          errors: [],
        }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const res = await commitImport({
      batchId: "b-1",
      adminKey: "test-admin-key",
      acknowledgeWarnings: true,
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/v1/admin/imports/b-1/commit",
      expect.objectContaining({
        method: "POST",
        headers: expect.objectContaining({
          Authorization: "Bearer test-admin-key",
        }),
      }),
    );
    expect(res.dryRun).toBe(false);
    expect(res.status).toBe("completed");
    expect(res.datasets[0]?.destinationTable).toBe("outlets (+ cost_centers)");
  });

  it("fetches import history with bearer auth", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:8000");
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      text: async () =>
        JSON.stringify({
          total: 1,
          items: [
            {
              batch_id: "b-1",
              status: "dry_run_completed",
              current_stage: "completed",
              dataset_type: "Outlets",
              mode: "csv",
              dry_run: true,
              file_names: ["outlets.csv"],
              total_files: 1,
              total_rows: 9,
              accepted_rows: 9,
              rejected_rows: 0,
              created_at: "2026-12-16T10:00:00Z",
            },
          ],
        }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const hist = await fetchImportHistory({ adminKey: "test-admin-key" });
    expect(hist.total).toBe(1);
    expect(hist.items[0]?.fileNames).toEqual(["outlets.csv"]);
  });

  it("streams NDJSON progress events during commit when onProgress is provided", async () => {
    vi.stubEnv("VITE_API_BASE_URL", "http://127.0.0.1:8000");
    const ndjson =
      [
        JSON.stringify({
          type: "progress",
          stage: "downloading",
          percent: 5,
          message: "Downloading from Storage",
        }),
        JSON.stringify({
          type: "progress",
          stage: "committing_table",
          percent: 82,
          table: "daily_sales",
          rows_processed: 100,
          rows_total: 100,
          message: "Writing daily_sales",
        }),
        JSON.stringify({
          type: "result",
          data: {
            batch_id: "b-2",
            status: "completed",
            dry_run: false,
            datasets: [],
            errors: [],
          },
        }),
      ].join("\n") + "\n";

    const encoder = new TextEncoder();
    const stream = new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(ndjson));
        controller.close();
      },
    });
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      headers: new Headers({ "content-type": "application/x-ndjson" }),
      body: stream,
    });
    vi.stubGlobal("fetch", fetchMock);

    const events: number[] = [];
    const res = await commitImport({
      batchId: "b-2",
      adminKey: "test-admin-key",
      onProgress: (ev) => events.push(ev.percent),
    });

    expect(fetchMock).toHaveBeenCalledWith(
      "http://127.0.0.1:8000/api/v1/admin/imports/b-2/commit?stream=true",
      expect.objectContaining({ method: "POST" }),
    );
    expect(events).toEqual([5, 82]);
    expect(res.status).toBe("completed");
  });
});

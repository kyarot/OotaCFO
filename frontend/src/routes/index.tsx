import { createFileRoute } from "@tanstack/react-router";
import { Info } from "lucide-react";
import { useCallback, useState } from "react";
import { AllocationReview } from "@/components/dashboard/AllocationReview";
import { CfoOverview } from "@/components/dashboard/CfoOverview";
import { Header } from "@/components/import/Header";
import { ImportConfiguration } from "@/components/import/ImportConfiguration";
import { ImportHistory } from "@/components/import/ImportHistory";
import { SelectedFileList, type SelectedFile } from "@/components/import/SelectedFileList";
import { UploadDropzone } from "@/components/import/UploadDropzone";
import { UploadProgress } from "@/components/import/UploadProgress";
import { ValidationSummary } from "@/components/import/ValidationSummary";
import {
  decidePaymentAllocation,
  fetchCfoOverview,
  fetchPaymentAllocations,
  type CfoOverviewResponse,
  type PaymentAllocationItem,
} from "@/lib/analytics-service";
import { getImportMode, isAccepted, type DatasetType } from "@/lib/import-files";
import {
  commitImport,
  fetchImportHistory,
  isBackendConfigured,
  uploadImport,
  type CommitProgressEvent,
  type ImportHistoryItem,
  type ImportResult,
} from "@/lib/import-service";

export const Route = createFileRoute("/")({
  head: () => ({
    meta: [
      { title: "Import financial data — Oota CFO" },
      {
        name: "description",
        content: "Upload restaurant financial workbooks or CSV files for validation in Oota CFO.",
      },
      { property: "og:title", content: "Import financial data — Oota CFO" },
      {
        property: "og:description",
        content: "Upload restaurant financial workbooks or CSV files for validation in Oota CFO.",
      },
      { property: "og:type", content: "website" },
      { name: "twitter:card", content: "summary" },
    ],
  }),
  component: Index,
});

type Phase = "idle" | "uploading" | "processing" | "success" | "errors";

// Visual demonstration values only. Never real import results.
const SAMPLE_SUCCESS: ImportResult = {
  datasets: [
    { dataset: "Daily Sales", totalRows: 2946, accepted: 2946, rejected: 0, status: "Validated" },
    {
      dataset: "Aggregator Payouts",
      totalRows: 208,
      accepted: 208,
      rejected: 0,
      status: "Validated",
    },
  ],
  errors: [],
};
const SAMPLE_ERRORS: ImportResult = {
  datasets: [
    {
      dataset: "Daily Sales",
      totalRows: 2946,
      accepted: 2944,
      rejected: 2,
      status: "Needs review",
    },
    {
      dataset: "Aggregator Payouts",
      totalRows: 208,
      accepted: 207,
      rejected: 1,
      status: "Needs review",
    },
  ],
  errors: [
    { description: "Net sales amount is not a number", worksheet: "Daily Sales", row: 118 },
    { description: "Date is outside the reporting period", worksheet: "Daily Sales", row: 2034 },
    { description: "Missing payout reference", worksheet: "Aggregator Payouts", row: 57 },
  ],
};
const SAMPLE_STATES: { label: string; phase: Phase }[] = [
  { label: "Uploading", phase: "uploading" },
  { label: "Processing", phase: "processing" },
  { label: "Success", phase: "success" },
  { label: "Errors", phase: "errors" },
];

function Index() {
  const connected = isBackendConfigured();
  const [activeTab, setActiveTab] = useState<"import" | "overview">("import");
  const [adminKey, setAdminKey] = useState("");
  const [files, setFiles] = useState<SelectedFile[]>([]);
  const [skipped, setSkipped] = useState<string[]>([]);
  const [datasetType, setDatasetType] = useState<DatasetType>("Auto-detect");
  const [phase, setPhase] = useState<Phase>("idle");
  const [percent, setPercent] = useState(0);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [committing, setCommitting] = useState(false);
  const [commitProgress, setCommitProgress] = useState<CommitProgressEvent | null>(null);
  const [commitLogs, setCommitLogs] = useState<string[]>([]);
  const [sample, setSample] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [historyItems, setHistoryItems] = useState<ImportHistoryItem[]>([]);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const [overviewData, setOverviewData] = useState<CfoOverviewResponse | null>(null);
  const [overviewLoading, setOverviewLoading] = useState(false);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");

  const [allocItems, setAllocItems] = useState<PaymentAllocationItem[]>([]);
  const [allocStatusFilter, setAllocStatusFilter] = useState<
    "proposed_needs_review" | "confirmed" | "rejected" | "all"
  >("proposed_needs_review");
  const [allocLoading, setAllocLoading] = useState(false);
  const [allocError, setAllocError] = useState<string | null>(null);
  const [busyAllocId, setBusyAllocId] = useState<string | null>(null);

  const busy = (!sample && (phase === "uploading" || phase === "processing")) || committing;
  const mode = getImportMode(files.map((f) => f.file.name));

  const loadHistory = useCallback(async () => {
    const trimmed = adminKey.trim();
    if (!connected || !trimmed) return;
    setHistoryLoading(true);
    setHistoryError(null);
    try {
      const resp = await fetchImportHistory({ adminKey: trimmed });
      setHistoryItems(resp.items);
    } catch (err) {
      setHistoryError(err instanceof Error ? err.message : "Failed to load import history.");
    } finally {
      setHistoryLoading(false);
    }
  }, [adminKey, connected]);

  const loadOverview = useCallback(
    async (overrideDates?: { dateFrom?: string; dateTo?: string }) => {
      const trimmed = adminKey.trim();
      if (!connected || !trimmed) return;
      setOverviewLoading(true);
      setOverviewError(null);
      try {
        const df = overrideDates ? overrideDates.dateFrom : dateFrom;
        const dt = overrideDates ? overrideDates.dateTo : dateTo;
        const resp = await fetchCfoOverview({
          adminKey: trimmed,
          dateFrom: df || undefined,
          dateTo: dt || undefined,
        });
        setOverviewData(resp);
      } catch (err) {
        setOverviewError(err instanceof Error ? err.message : "Failed to load CFO overview.");
      } finally {
        setOverviewLoading(false);
      }
    },
    [adminKey, connected, dateFrom, dateTo],
  );

  const loadAllocations = useCallback(
    async (statusOverride?: "proposed_needs_review" | "confirmed" | "rejected" | "all") => {
      const trimmed = adminKey.trim();
      if (!connected || !trimmed) return;
      setAllocLoading(true);
      setAllocError(null);
      try {
        const resp = await fetchPaymentAllocations({
          adminKey: trimmed,
          status: statusOverride ?? allocStatusFilter,
        });
        setAllocItems(resp.items);
      } catch (err) {
        setAllocError(err instanceof Error ? err.message : "Failed to load payment allocations.");
      } finally {
        setAllocLoading(false);
      }
    },
    [adminKey, allocStatusFilter, connected],
  );

  const handleTabChange = (tab: "import" | "overview") => {
    setActiveTab(tab);
    if (tab === "overview" && connected && adminKey.trim()) {
      if (!overviewData && !overviewLoading) void loadOverview();
      if (allocItems.length === 0 && !allocLoading) void loadAllocations();
    }
  };

  const handleAllocationDecision = async (
    allocationId: string,
    decision: "confirmed" | "rejected",
  ) => {
    const trimmed = adminKey.trim();
    if (!connected || !trimmed) return;
    setBusyAllocId(allocationId);
    setAllocError(null);
    try {
      await decidePaymentAllocation({
        allocationId,
        decision,
        adminKey: trimmed,
      });
      await Promise.all([loadAllocations(), loadOverview()]);
    } catch (err) {
      setAllocError(err instanceof Error ? err.message : "Failed to save allocation decision.");
    } finally {
      setBusyAllocId(null);
    }
  };

  const reset = () => {
    setPhase("idle");
    setResult(null);
    setSample(false);
    setNotice(null);
  };

  const addFiles = (incoming: File[]) => {
    const ok = incoming.filter((f) => isAccepted(f.name));
    setSkipped(incoming.filter((f) => !isAccepted(f.name)).map((f) => f.name));
    reset();
    setFiles((prev) => {
      const seen = new Set(prev.map((p) => `${p.file.name}:${p.file.size}`));
      const fresh = ok.filter((f) => !seen.has(`${f.name}:${f.size}`));
      return [...prev, ...fresh.map((file) => ({ id: crypto.randomUUID(), file }))];
    });
  };

  const clearAll = () => {
    setFiles([]);
    setSkipped([]);
    reset();
  };

  const upload = async () => {
    setSample(false);
    setResult(null);
    if (!connected) {
      setPhase("idle");
      setNotice(
        "Nothing was uploaded. The import service is not connected yet, so your files have only been selected on this device.",
      );
      return;
    }
    if (!adminKey.trim()) {
      setPhase("idle");
      setNotice("Enter your Admin Access Key before validating or importing files.");
      return;
    }
    setNotice(null);
    setPercent(0);
    setPhase("uploading");
    try {
      const res = await uploadImport({
        files: files.map((f) => f.file),
        datasetType,
        mode,
        dryRun: true,
        adminKey: adminKey.trim(),
        onProgress: (p) => {
          setPercent(p);
          if (p >= 100) setPhase("processing");
        },
      });
      setResult(res);
      setPhase(
        res.errors.length > 0 || res.datasets.some((d) => d.rejected > 0) ? "errors" : "success",
      );
      void loadHistory();
    } catch (err) {
      setPhase("idle");
      setNotice(err instanceof Error ? err.message : "The upload failed.");
    }
  };

  const handleConfirmCommit = async (acknowledgeWarnings: boolean) => {
    if (!result?.batchId || !adminKey.trim()) return;
    setCommitting(true);
    setCommitProgress({
      stage: "connecting",
      percent: 2,
      rowsProcessed: 0,
      rowsTotal: 0,
      message: "Sending commit request to backend & Supabase...",
    });
    setCommitLogs([]);
    setNotice(null);
    try {
      const committed = await commitImport({
        batchId: result.batchId,
        adminKey: adminKey.trim(),
        acknowledgeWarnings,
        onProgress: (ev) => {
          setCommitProgress(ev);
          setCommitLogs((prev) => {
            const stamp = new Date().toLocaleTimeString();
            const entry = `[${stamp}] ${ev.percent}% — ${ev.message}`;
            if (prev[prev.length - 1]?.endsWith(ev.message)) return prev;
            return [...prev.slice(-19), entry];
          });
        },
      });
      setResult(committed);
      setPhase(
        committed.errors.length > 0 || committed.datasets.some((d) => d.rejected > 0)
          ? "errors"
          : "success",
      );
      void loadHistory();
    } catch (err) {
      setNotice(err instanceof Error ? err.message : "Database commit failed.");
    } finally {
      setCommitting(false);
    }
  };

  const showSample = (p: Phase) => {
    setNotice(null);
    setSample(true);
    setPercent(64);
    setResult(p === "success" ? SAMPLE_SUCCESS : p === "errors" ? SAMPLE_ERRORS : null);
    setPhase(p);
  };

  return (
    <div className="min-h-screen bg-background text-foreground">
      <Header
        activeTab={activeTab}
        onTabChange={handleTabChange}
        pendingReviews={overviewData?.kpis.pendingAllocationReviews}
      />
      <main className="mx-auto max-w-[1080px] px-5 pb-24 pt-14 sm:px-8 sm:pt-20">
        <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
          {activeTab === "overview"
            ? "Financial overview & reconciliation."
            : "Import your financial data."}
        </h1>
        <p className="mt-3 max-w-xl text-[15px] leading-relaxed text-muted-foreground">
          {activeTab === "overview"
            ? "Inspect verified restaurant KPIs, outlet & channel revenue, overdue vendors, and review ambiguous bank-to-invoice payment matches."
            : "Upload your restaurant's financial workbooks or CSV files. We'll validate, preview and commit your data after explicit confirmation."}
        </p>

        {!connected ? (
          <p className="mt-8 flex items-start gap-2.5 rounded-xl border border-border bg-surface px-4 py-3 text-sm text-muted-foreground">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-foreground" aria-hidden="true" />
            <span>
              <span className="font-medium text-foreground">Preview mode.</span> The import service
              is not connected. Files are only selected locally — nothing is uploaded, imported or
              stored.
            </span>
          </p>
        ) : (
          <div className="mt-8 rounded-xl border border-border bg-surface p-4">
            <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
              <div className="flex-1 space-y-1">
                <label htmlFor="admin-access-key" className="block text-xs font-medium">
                  Admin Access Key
                </label>
                <input
                  id="admin-access-key"
                  type="password"
                  value={adminKey}
                  onChange={(e) => setAdminKey(e.target.value)}
                  placeholder="Enter ADMIN_API_KEY (held in memory only)"
                  autoComplete="off"
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 font-mono text-sm outline-none focus:border-foreground"
                />
              </div>
              {activeTab === "import" ? (
                <button
                  type="button"
                  onClick={() => void loadHistory()}
                  disabled={!adminKey.trim() || historyLoading}
                  className="btn-3d-light rounded-lg px-4 py-2 text-sm font-medium disabled:opacity-40"
                >
                  {historyLoading ? "Loading..." : "Load history"}
                </button>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    void loadOverview();
                    void loadAllocations();
                  }}
                  disabled={!adminKey.trim() || overviewLoading || allocLoading}
                  className="btn-3d-light rounded-lg px-4 py-2 text-sm font-medium disabled:opacity-40"
                >
                  {overviewLoading || allocLoading ? "Loading..." : "Load overview"}
                </button>
              )}
            </div>
            <p className="mt-2 text-xs text-muted-foreground">
              Stored in session memory only — never written to localStorage or browser cookies.
            </p>
          </div>
        )}

        {activeTab === "overview" ? (
          <div className="mt-8 space-y-10">
            <CfoOverview
              data={overviewData}
              loading={overviewLoading}
              error={overviewError}
              hasAdminKey={Boolean(adminKey.trim())}
              connected={connected}
              dateFrom={dateFrom}
              dateTo={dateTo}
              onDateFromChange={setDateFrom}
              onDateToChange={setDateTo}
              onRefresh={() => void loadOverview()}
              onResetDates={() => {
                setDateFrom("");
                setDateTo("");
                void loadOverview({ dateFrom: "", dateTo: "" });
              }}
            />
            <AllocationReview
              items={allocItems}
              statusFilter={allocStatusFilter}
              loading={allocLoading}
              error={allocError}
              busyId={busyAllocId}
              connected={connected}
              hasAdminKey={Boolean(adminKey.trim())}
              onStatusFilterChange={(nextStatus) => {
                setAllocStatusFilter(nextStatus);
                void loadAllocations(nextStatus);
              }}
              onRefresh={() => void loadAllocations()}
              onDecide={(id, decision) => void handleAllocationDecision(id, decision)}
            />
          </div>
        ) : (
          <>
            <div className="mt-6 space-y-6">
              <UploadDropzone onFiles={addFiles} disabled={busy} />

              {skipped.length > 0 && (
                <p role="alert" className="text-sm text-destructive">
                  Not added — only XLSX, XLS and CSV files are supported: {skipped.join(", ")}
                </p>
              )}

              <SelectedFileList
                files={files}
                disabled={busy}
                onClear={clearAll}
                onRemove={(id) => {
                  setFiles((prev) => prev.filter((f) => f.id !== id));
                  reset();
                }}
              />

              {files.length > 0 && (
                <ImportConfiguration
                  mode={mode}
                  value={datasetType}
                  onChange={setDatasetType}
                  disabled={busy}
                />
              )}

              <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
                <button
                  type="button"
                  onClick={upload}
                  disabled={files.length === 0 || busy}
                  className="btn-3d rounded-lg px-5 py-2.5 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
                >
                  Upload and Validate Data
                </button>
                <button
                  type="button"
                  onClick={clearAll}
                  disabled={files.length === 0 || busy}
                  className="rounded-lg px-4 py-2.5 text-sm text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
                >
                  Clear all files
                </button>
              </div>

              {notice && (
                <p
                  role="status"
                  className="rounded-xl border border-border bg-surface px-4 py-3 text-sm"
                >
                  {notice}
                </p>
              )}

              {!connected && (
                <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
                  <span>Preview screen states with sample values:</span>
                  {SAMPLE_STATES.map((s) => (
                    <button
                      key={s.label}
                      type="button"
                      onClick={() => showSample(s.phase)}
                      aria-pressed={sample && phase === s.phase}
                      className={`rounded-md border px-2 py-1 transition-colors hover:text-foreground ${
                        sample && phase === s.phase
                          ? "border-foreground text-foreground"
                          : "border-border"
                      }`}
                    >
                      {s.label}
                    </button>
                  ))}
                  {sample && (
                    <button type="button" onClick={reset} className="underline underline-offset-2">
                      Hide
                    </button>
                  )}
                </div>
              )}

              {sample && (
                <p className="text-xs text-muted-foreground">
                  Sample only — these values are for demonstration and are not real import results.
                </p>
              )}

              {(phase === "uploading" || phase === "processing") && (
                <UploadProgress
                  phase={phase}
                  percent={percent}
                  {...(sample ? { activeStage: 2 } : {})}
                />
              )}

              {(phase === "success" || phase === "errors") && result && (
                <ValidationSummary
                  result={result}
                  committing={committing}
                  commitProgress={commitProgress}
                  commitLogs={commitLogs}
                  onConfirmCommit={handleConfirmCommit}
                />
              )}
            </div>

            <div className="mt-16">
              <ImportHistory
                connected={connected}
                hasAdminKey={Boolean(adminKey.trim())}
                items={historyItems}
                loading={historyLoading}
                error={historyError}
                onRefresh={() => void loadHistory()}
              />
            </div>
          </>
        )}
      </main>
    </div>
  );
}

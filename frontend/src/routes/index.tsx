import { createFileRoute } from "@tanstack/react-router";
import { Info } from "lucide-react";
import { useState } from "react";
import { Header } from "@/components/import/Header";
import { ImportConfiguration } from "@/components/import/ImportConfiguration";
import { ImportHistory } from "@/components/import/ImportHistory";
import { SelectedFileList, type SelectedFile } from "@/components/import/SelectedFileList";
import { UploadDropzone } from "@/components/import/UploadDropzone";
import { UploadProgress } from "@/components/import/UploadProgress";
import { ValidationSummary } from "@/components/import/ValidationSummary";
import { getImportMode, isAccepted, type DatasetType } from "@/lib/import-files";
import { isBackendConfigured, uploadImport, type ImportResult } from "@/lib/import-service";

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
  const [files, setFiles] = useState<SelectedFile[]>([]);
  const [skipped, setSkipped] = useState<string[]>([]);
  const [datasetType, setDatasetType] = useState<DatasetType>("Auto-detect");
  const [phase, setPhase] = useState<Phase>("idle");
  const [percent, setPercent] = useState(0);
  const [result, setResult] = useState<ImportResult | null>(null);
  const [sample, setSample] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const busy = !sample && (phase === "uploading" || phase === "processing");
  const mode = getImportMode(files.map((f) => f.file.name));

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
    setNotice(null);
    setPercent(0);
    setPhase("uploading");
    try {
      const res = await uploadImport({
        files: files.map((f) => f.file),
        datasetType,
        mode,
        onProgress: (p) => {
          setPercent(p);
          if (p >= 100) setPhase("processing");
        },
      });
      setResult(res);
      setPhase(
        res.errors.length > 0 || res.datasets.some((d) => d.rejected > 0) ? "errors" : "success",
      );
    } catch (err) {
      setPhase("idle");
      setNotice(err instanceof Error ? err.message : "The upload failed.");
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
      <Header />
      <main className="mx-auto max-w-[1080px] px-5 pb-24 pt-14 sm:px-8 sm:pt-20">
        <h1 className="text-3xl font-semibold tracking-tight sm:text-4xl">
          Import your financial data.
        </h1>
        <p className="mt-3 max-w-xl text-[15px] leading-relaxed text-muted-foreground">
          Upload your restaurant's financial workbooks or CSV files. We'll validate, organize and
          prepare your data for financial analysis.
        </p>

        {!connected && (
          <p className="mt-8 flex items-start gap-2.5 rounded-xl border border-border bg-surface px-4 py-3 text-sm text-muted-foreground">
            <Info className="mt-0.5 h-4 w-4 shrink-0 text-foreground" aria-hidden="true" />
            <span>
              <span className="font-medium text-foreground">Preview mode.</span> The import service
              is not connected. Files are only selected locally — nothing is uploaded, imported or
              stored.
            </span>
          </p>
        )}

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
            <ValidationSummary result={result} />
          )}
        </div>

        <div className="mt-16">
          <ImportHistory />
        </div>
      </main>
    </div>
  );
}

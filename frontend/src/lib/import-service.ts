// Isolated upload, commit, and history service. UI components never talk to the network directly.
// Submits Step A multipart/form-data to POST {VITE_API_BASE_URL}/api/v1/admin/import,
// Step B confirmation to POST {VITE_API_BASE_URL}/api/v1/admin/imports/{batchId}/commit,
// and fetches history from GET {VITE_API_BASE_URL}/api/v1/admin/imports.
import type { DatasetType } from "./import-files";

export interface DatasetSummary {
  dataset: string;
  datasetKind?: string | undefined;
  category?: string | undefined;
  destinationTable?: string | undefined;
  totalRows: number;
  accepted: number;
  rejected: number;
  errors?: number | undefined;
  warnings?: number | undefined;
  status: string;
  previewColumns?: string[] | undefined;
  previewRows?: Record<string, unknown>[] | undefined;
}

export interface RowError {
  description: string;
  worksheet: string;
  row: number;
  severity?: string | undefined;
  errorCode?: string | undefined;
  fieldName?: string | undefined;
}

export interface WarningSample {
  severity: string;
  errorCode: string;
  sourceSheet: string;
  sourceRowNumber?: number | undefined;
  fieldName?: string | undefined;
  description: string;
}

export interface ConflictSummary {
  hasConflicts: boolean;
  conflictCount?: number | undefined;
}

export interface CommitProgressEvent {
  stage: string;
  percent: number;
  table?: string | undefined;
  rowsProcessed: number;
  rowsTotal: number;
  message: string;
}

export interface ImportResult {
  batchId?: string | undefined;
  status?: string | undefined;
  dryRun?: boolean | undefined;
  canCommit?: boolean | undefined;
  requiresWarningAcknowledgement?: boolean | undefined;
  warningCount?: number | undefined;
  errorCount?: number | undefined;
  message?: string | undefined;
  datasets: DatasetSummary[];
  errors: RowError[];
  warningsSample?: WarningSample[] | undefined;
  conflicts?: ConflictSummary | undefined;
}

export interface ImportHistoryItem {
  batchId: string;
  status: string;
  currentStage: string;
  datasetType: string;
  mode: string;
  dryRun: boolean;
  fileNames: string[];
  totalFiles: number;
  totalRows: number;
  acceptedRows: number;
  rejectedRows: number;
  createdAt: string;
  completedAt?: string | undefined;
}

const IMPORT_PATH = "/api/v1/admin/import";
const IMPORTS_PATH = "/api/v1/admin/imports";

function getBaseUrl(): string {
  const value: unknown = import.meta.env["VITE_API_BASE_URL"];
  return typeof value === "string" ? value.trim().replace(/\/+$/, "") : "";
}

/** False means preview mode: files are only selected locally. */
export function isBackendConfigured(): boolean {
  return getBaseUrl() !== "";
}

function num(v: unknown): number {
  return typeof v === "number" && Number.isFinite(v) ? v : 0;
}
function str(v: unknown): string {
  return typeof v === "string" ? v : "";
}
function bool(v: unknown): boolean | undefined {
  return typeof v === "boolean" ? v : undefined;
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
    // fallback below
  }
  return `The import service responded with an error (${status}).`;
}

function parseResult(raw: unknown): ImportResult {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const datasets = Array.isArray(obj["datasets"]) ? obj["datasets"] : [];
  const errors = Array.isArray(obj["errors"]) ? obj["errors"] : [];
  const warnings = Array.isArray(obj["warnings_sample"]) ? obj["warnings_sample"] : [];
  const rawConflicts =
    obj["conflicts"] && typeof obj["conflicts"] === "object"
      ? (obj["conflicts"] as Record<string, unknown>)
      : undefined;

  return {
    batchId: str(obj["batch_id"] ?? obj["batchId"]) || undefined,
    status: str(obj["status"]) || undefined,
    dryRun: bool(obj["dry_run"] ?? obj["dryRun"]),
    canCommit: bool(obj["can_commit"] ?? obj["canCommit"]),
    requiresWarningAcknowledgement: bool(
      obj["requires_warning_acknowledgement"] ?? obj["requiresWarningAcknowledgement"],
    ),
    warningCount: typeof obj["warning_count"] === "number" ? obj["warning_count"] : undefined,
    errorCount: typeof obj["error_count"] === "number" ? obj["error_count"] : undefined,
    message: str(obj["message"]) || undefined,
    datasets: datasets.map((d: Record<string, unknown>) => ({
      dataset: str(d["dataset"]),
      datasetKind: str(d["dataset_kind"]) || undefined,
      category: str(d["category"]) || undefined,
      destinationTable: str(d["destination_table"]) || undefined,
      totalRows: num(d["total_rows"] ?? d["totalRows"]),
      accepted: num(d["accepted"]),
      rejected: num(d["rejected"]),
      errors: typeof d["errors"] === "number" ? d["errors"] : undefined,
      warnings: typeof d["warnings"] === "number" ? d["warnings"] : undefined,
      status: str(d["status"]),
      previewColumns: Array.isArray(d["preview_columns"])
        ? (d["preview_columns"] as unknown[]).map((c) => String(c))
        : undefined,
      previewRows: Array.isArray(d["preview_rows"])
        ? (d["preview_rows"] as Record<string, unknown>[])
        : undefined,
    })),
    errors: errors.map((e: Record<string, unknown>) => ({
      description: str(e["description"]),
      worksheet: str(e["worksheet"]),
      row: num(e["row"]),
      severity: str(e["severity"]) || undefined,
      errorCode: str(e["error_code"]) || undefined,
      fieldName: str(e["field_name"]) || undefined,
    })),
    warningsSample: warnings.map((w: Record<string, unknown>) => ({
      severity: str(w["severity"]) || "WARNING",
      errorCode: str(w["error_code"]),
      sourceSheet: str(w["source_sheet"]),
      sourceRowNumber:
        typeof w["source_row_number"] === "number" ? w["source_row_number"] : undefined,
      fieldName: str(w["field_name"]) || undefined,
      description: str(w["description"]),
    })),
    conflicts: rawConflicts
      ? {
          hasConflicts: Boolean(rawConflicts["has_conflicts"]),
          conflictCount:
            typeof rawConflicts["conflict_count"] === "number"
              ? rawConflicts["conflict_count"]
              : undefined,
        }
      : undefined,
  };
}

export function uploadImport(args: {
  files: File[];
  datasetType: DatasetType;
  mode: string;
  dryRun?: boolean;
  adminKey?: string;
  tenantId?: string;
  onProgress: (percent: number) => void;
}): Promise<ImportResult> {
  const base = getBaseUrl();
  if (!base) return Promise.reject(new Error("Backend is not connected."));

  const form = new FormData();
  for (const file of args.files) form.append("files", file, file.name);
  form.append("dataset_type", args.datasetType);
  form.append("mode", args.mode);
  form.append("dry_run", String(args.dryRun ?? true));

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${base}${IMPORT_PATH}`);
    if (args.adminKey?.trim()) {
      xhr.setRequestHeader("Authorization", `Bearer ${args.adminKey.trim()}`);
    }
    if (args.tenantId?.trim()) {
      xhr.setRequestHeader("X-Tenant-ID", args.tenantId.trim());
    }
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) args.onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onerror = () => reject(new Error("Could not reach the import service."));
    xhr.onload = () => {
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new Error(extractApiErrorMessage(xhr.responseText, xhr.status)));
        return;
      }
      try {
        resolve(parseResult(JSON.parse(xhr.responseText)));
      } catch {
        reject(new Error("The import service returned an unreadable response."));
      }
    };
    xhr.send(form);
  });
}

export async function commitImport(args: {
  batchId: string;
  adminKey: string;
  tenantId?: string;
  acknowledgeWarnings?: boolean;
  allowPartial?: boolean;
  onProgress?: (event: CommitProgressEvent) => void;
}): Promise<ImportResult> {
  const base = getBaseUrl();
  if (!base) throw new Error("Backend is not connected.");

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    Authorization: `Bearer ${args.adminKey.trim()}`,
  };
  if (args.tenantId?.trim()) headers["X-Tenant-ID"] = args.tenantId.trim();

  const useStream = typeof args.onProgress === "function";
  const url = `${base}${IMPORTS_PATH}/${encodeURIComponent(args.batchId)}/commit${useStream ? "?stream=true" : ""}`;
  const resp = await fetch(url, {
    method: "POST",
    headers,
    body: JSON.stringify({
      acknowledge_warnings: Boolean(args.acknowledgeWarnings),
      allow_partial: Boolean(args.allowPartial),
    }),
  });
  if (!resp.ok) {
    const text = await resp.text();
    throw new Error(extractApiErrorMessage(text, resp.status));
  }

  const contentType = resp.headers?.get("content-type") ?? "";
  if (useStream && resp.body && contentType.includes("ndjson")) {
    const reader = resp.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let finalResult: ImportResult | null = null;

    const handleLine = (line: string) => {
      const trimmed = line.trim();
      if (!trimmed) return;
      const ev = JSON.parse(trimmed) as Record<string, unknown>;
      const evType = str(ev["type"]);
      if (evType === "progress") {
        args.onProgress?.({
          stage: str(ev["stage"]),
          percent: num(ev["percent"]),
          table: str(ev["table"]) || undefined,
          rowsProcessed: num(ev["rows_processed"]),
          rowsTotal: num(ev["rows_total"]),
          message: str(ev["message"]),
        });
      } else if (evType === "error") {
        throw new Error(str(ev["message"]) || "Database commit failed.");
      } else if (evType === "result") {
        finalResult = parseResult(ev["data"]);
      }
    };

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) handleLine(line);
    }
    if (buffer.trim()) handleLine(buffer);
    if (!finalResult) {
      throw new Error("The import stream ended before confirmation was received.");
    }
    return finalResult;
  }

  const text = await resp.text();
  return parseResult(JSON.parse(text));
}

export async function fetchImportHistory(args: {
  adminKey: string;
  tenantId?: string;
  limit?: number;
  offset?: number;
}): Promise<{ items: ImportHistoryItem[]; total: number }> {
  const base = getBaseUrl();
  if (!base) throw new Error("Backend is not connected.");

  const headers: Record<string, string> = {
    Authorization: `Bearer ${args.adminKey.trim()}`,
  };
  if (args.tenantId?.trim()) headers["X-Tenant-ID"] = args.tenantId.trim();

  const limit = args.limit ?? 20;
  const offset = args.offset ?? 0;
  const resp = await fetch(`${base}${IMPORTS_PATH}?limit=${limit}&offset=${offset}`, {
    method: "GET",
    headers,
  });
  const text = await resp.text();
  if (!resp.ok) {
    throw new Error(extractApiErrorMessage(text, resp.status));
  }
  const parsed = JSON.parse(text) as Record<string, unknown>;
  const rawItems = Array.isArray(parsed["items"]) ? parsed["items"] : [];
  return {
    total: num(parsed["total"]),
    items: rawItems.map((it: Record<string, unknown>) => ({
      batchId: str(it["batch_id"] ?? it["batchId"]),
      status: str(it["status"]),
      currentStage: str(it["current_stage"] ?? it["currentStage"]),
      datasetType: str(it["dataset_type"] ?? it["datasetType"]),
      mode: str(it["mode"]),
      dryRun: Boolean(it["dry_run"] ?? it["dryRun"]),
      fileNames: Array.isArray(it["file_names"])
        ? (it["file_names"] as unknown[]).map((f) => String(f))
        : [],
      totalFiles: num(it["total_files"]),
      totalRows: num(it["total_rows"]),
      acceptedRows: num(it["accepted_rows"]),
      rejectedRows: num(it["rejected_rows"]),
      createdAt: str(it["created_at"]),
      completedAt: str(it["completed_at"]) || undefined,
    })),
  };
}

export function buildErrorReportCsv(errors: RowError[]): string {
  const esc = (v: string) => `"${v.replace(/"/g, '""')}"`;
  const lines = errors.map((e) => [esc(e.worksheet), String(e.row), esc(e.description)].join(","));
  return ["Source worksheet,Source row,Error description", ...lines].join("\n");
}

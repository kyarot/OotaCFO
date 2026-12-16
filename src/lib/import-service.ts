// Isolated upload service. UI components never talk to the network directly.
// Submits multipart/form-data to POST {VITE_API_BASE_URL}/api/v1/admin/import.
import type { DatasetType } from "./import-files";

export interface DatasetSummary {
  dataset: string;
  totalRows: number;
  accepted: number;
  rejected: number;
  status: string;
}

export interface RowError {
  description: string;
  worksheet: string;
  row: number;
}

export interface ImportResult {
  datasets: DatasetSummary[];
  errors: RowError[];
}

const IMPORT_PATH = "/api/v1/admin/import";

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

// The backend contract is not final; read the response defensively.
function parseResult(raw: unknown): ImportResult {
  const obj = (raw && typeof raw === "object" ? raw : {}) as Record<string, unknown>;
  const datasets = Array.isArray(obj["datasets"]) ? obj["datasets"] : [];
  const errors = Array.isArray(obj["errors"]) ? obj["errors"] : [];
  return {
    datasets: datasets.map((d: Record<string, unknown>) => ({
      dataset: str(d["dataset"]),
      totalRows: num(d["total_rows"] ?? d["totalRows"]),
      accepted: num(d["accepted"]),
      rejected: num(d["rejected"]),
      status: str(d["status"]),
    })),
    errors: errors.map((e: Record<string, unknown>) => ({
      description: str(e["description"]),
      worksheet: str(e["worksheet"]),
      row: num(e["row"]),
    })),
  };
}

export function uploadImport(args: {
  files: File[];
  datasetType: DatasetType;
  mode: string;
  onProgress: (percent: number) => void;
}): Promise<ImportResult> {
  const base = getBaseUrl();
  if (!base) return Promise.reject(new Error("Backend is not connected."));

  const form = new FormData();
  for (const file of args.files) form.append("files", file, file.name);
  form.append("dataset_type", args.datasetType);
  form.append("mode", args.mode);

  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", `${base}${IMPORT_PATH}`);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) args.onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onerror = () => reject(new Error("Could not reach the import service."));
    xhr.onload = () => {
      if (xhr.status < 200 || xhr.status >= 300) {
        reject(new Error(`The import service responded with an error (${xhr.status}).`));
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

export function buildErrorReportCsv(errors: RowError[]): string {
  const esc = (v: string) => `"${v.replace(/"/g, '""')}"`;
  const lines = errors.map((e) => [esc(e.worksheet), String(e.row), esc(e.description)].join(","));
  return ["Source worksheet,Source row,Error description", ...lines].join("\n");
}

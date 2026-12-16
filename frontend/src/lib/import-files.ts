// Pure rules for file selection. No UI and no network here.
export const ACCEPTED_EXTENSIONS = ["xlsx", "xls", "csv"] as const;

export const DATASET_TYPES = [
  "Auto-detect",
  "Outlets",
  "Vendor Master",
  "Bank Accounts",
  "Daily Sales",
  "Aggregator Payouts",
  "Purchase Invoices",
  "Bank Transactions",
  "Catering Invoices",
  "Petty Cash",
  "Cash / UPI Variance",
] as const;
export type DatasetType = (typeof DATASET_TYPES)[number];

export function getExtension(name: string): string {
  const i = name.lastIndexOf(".");
  return i <= 0 ? "" : name.slice(i + 1).toLowerCase();
}

export function isAccepted(name: string): boolean {
  return (ACCEPTED_EXTENSIONS as readonly string[]).includes(getExtension(name));
}

export function isWorkbook(name: string): boolean {
  const ext = getExtension(name);
  return ext === "xlsx" || ext === "xls";
}

export type ImportMode = "none" | "workbook" | "csv" | "mixed";

export function getImportMode(names: string[]): ImportMode {
  if (names.length === 0) return "none";
  const workbooks = names.filter(isWorkbook).length;
  if (workbooks === names.length) return "workbook";
  if (workbooks === 0) return "csv";
  return "mixed";
}

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

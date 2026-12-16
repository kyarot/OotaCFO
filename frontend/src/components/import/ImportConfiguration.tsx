import { DATASET_TYPES, type DatasetType, type ImportMode } from "@/lib/import-files";

export function ImportConfiguration({
  mode,
  value,
  onChange,
  disabled,
}: {
  mode: ImportMode;
  value: DatasetType;
  onChange: (v: DatasetType) => void;
  disabled: boolean;
}) {
  const hasWorkbook = mode === "workbook" || mode === "mixed";
  const hasCsv = mode === "csv" || mode === "mixed";
  return (
    <section className="rounded-xl border border-border bg-surface px-4 py-4">
      <h3 className="text-sm font-medium">Import configuration</h3>
      <div className="mt-3 flex flex-col gap-3 sm:flex-row sm:items-center sm:gap-6">
        {hasWorkbook && (
          <p className="text-sm text-muted-foreground">
            <span className="font-medium text-foreground">Workbook mode</span> — worksheets are
            identified automatically.
          </p>
        )}
        {hasCsv && (
          <label className="flex items-center gap-3 text-sm text-muted-foreground">
            CSV dataset type
            <select
              value={value}
              disabled={disabled}
              onChange={(e) => onChange(e.target.value as DatasetType)}
              className="rounded-lg border border-input bg-surface px-3 py-1.5 text-sm text-foreground focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
            >
              {DATASET_TYPES.map((t) => (
                <option key={t}>{t}</option>
              ))}
            </select>
          </label>
        )}
      </div>
    </section>
  );
}

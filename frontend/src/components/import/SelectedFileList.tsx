import { FileSpreadsheet, FileText, X } from "lucide-react";
import { formatSize, getExtension, isWorkbook } from "@/lib/import-files";

export interface SelectedFile {
  id: string;
  file: File;
}

export function SelectedFileList({
  files,
  onRemove,
  onClear,
  disabled,
}: {
  files: SelectedFile[];
  onRemove: (id: string) => void;
  onClear: () => void;
  disabled: boolean;
}) {
  if (files.length === 0) return null;
  return (
    <section aria-label="Selected files">
      <div className="flex items-center justify-between">
        <h3 className="text-sm font-medium">
          Selected files <span className="text-muted-foreground">({files.length})</span>
        </h3>
        <button
          type="button"
          onClick={onClear}
          disabled={disabled}
          className="text-xs text-muted-foreground transition-colors hover:text-foreground disabled:opacity-40"
        >
          Clear selection
        </button>
      </div>
      <ul className="mt-3 divide-y divide-border rounded-xl border border-border bg-surface">
        {files.map(({ id, file }) => {
          const Icon = isWorkbook(file.name) ? FileSpreadsheet : FileText;
          return (
            <li
              key={id}
              className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-3 px-4 py-3"
            >
              <Icon
                className="h-5 w-5 shrink-0 text-foreground"
                strokeWidth={1.5}
                aria-hidden="true"
              />
              <div className="min-w-0">
                <p className="truncate text-sm font-medium">{file.name}</p>
                <p className="mt-0.5 font-mono text-[11px] text-muted-foreground">
                  {getExtension(file.name).toUpperCase()} · {formatSize(file.size)} · Selected
                </p>
              </div>
              <button
                type="button"
                onClick={() => onRemove(id)}
                disabled={disabled}
                aria-label={`Remove ${file.name}`}
                className="rounded-md p-1.5 text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40"
              >
                <X className="h-4 w-4" aria-hidden="true" />
              </button>
            </li>
          );
        })}
      </ul>
    </section>
  );
}

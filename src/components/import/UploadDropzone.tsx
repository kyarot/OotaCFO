import { CloudUpload } from "lucide-react";
import { useRef, useState } from "react";

export function UploadDropzone({
  onFiles,
  disabled,
}: {
  onFiles: (files: File[]) => void;
  disabled: boolean;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [dragging, setDragging] = useState(false);

  return (
    <div
      onDragOver={(e) => {
        e.preventDefault();
        if (!disabled) setDragging(true);
      }}
      onDragLeave={() => setDragging(false)}
      onDrop={(e) => {
        e.preventDefault();
        setDragging(false);
        if (!disabled) onFiles(Array.from(e.dataTransfer.files));
      }}
      className={`flex flex-col items-center rounded-xl border border-dashed px-6 py-12 text-center transition-colors duration-200 ${
        dragging
          ? "border-foreground bg-muted"
          : "border-input bg-surface hover:border-muted-foreground"
      }`}
    >
      <CloudUpload className="h-7 w-7 text-muted-foreground" strokeWidth={1.5} aria-hidden="true" />
      <h2 className="mt-4 text-base font-medium">Drop your files here.</h2>
      <p className="mt-1 text-sm text-muted-foreground">or browse files from your computer.</p>
      <button
        type="button"
        disabled={disabled}
        onClick={() => inputRef.current?.click()}
        className="btn-3d-light mt-6 rounded-lg px-4 py-2 text-sm font-medium focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-ring"
      >
        Browse Files
      </button>
      <input
        ref={inputRef}
        type="file"
        multiple
        accept=".xlsx,.xls,.csv"
        aria-label="Choose financial files"
        className="sr-only"
        tabIndex={-1}
        onChange={(e) => {
          onFiles(Array.from(e.target.files ?? []));
          e.target.value = "";
        }}
      />
      <p className="mt-5 font-mono text-[11px] tracking-wide text-muted-foreground">
        XLSX · XLS · CSV
      </p>
    </div>
  );
}

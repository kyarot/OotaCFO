import { Check, LoaderCircle } from "lucide-react";

const STAGES = [
  "Reading files",
  "Identifying worksheets and columns",
  "Normalizing financial records",
  "Validating data",
  "Preparing database import",
];

export function UploadProgress({
  phase,
  percent,
  activeStage,
}: {
  phase: "uploading" | "processing";
  percent: number;
  /** Only known in the sample preview; a live backend does not report stages yet. */
  activeStage?: number;
}) {
  return (
    <section className="rounded-xl border border-border bg-surface px-5 py-5" aria-live="polite">
      {phase === "uploading" ? (
        <>
          <div className="flex items-center justify-between text-sm">
            <p className="font-medium">Uploading your financial data...</p>
            <span className="font-mono text-xs text-muted-foreground">{percent}%</span>
          </div>
          <div
            className="mt-3 h-1 overflow-hidden rounded-full bg-muted"
            role="progressbar"
            aria-valuenow={percent}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div
              className="h-full rounded-full bg-foreground transition-[width] duration-300"
              style={{ width: `${percent}%` }}
            />
          </div>
        </>
      ) : (
        <>
          <p className="flex items-start gap-2 text-sm font-medium">
            <LoaderCircle className="mt-0.5 h-4 w-4 shrink-0 animate-spin" aria-hidden="true" />
            Your files have been uploaded. We're validating and processing the records.
          </p>
          <ol className="mt-4 space-y-2.5">
            {STAGES.map((stage, i) => {
              const done = activeStage !== undefined && i < activeStage;
              const active = activeStage === i;
              return (
                <li key={stage} className="flex items-center gap-3 text-sm">
                  <span
                    className={`flex h-4 w-4 shrink-0 items-center justify-center rounded-full border ${
                      done
                        ? "border-foreground bg-foreground"
                        : active
                          ? "border-foreground"
                          : "border-input"
                    }`}
                  >
                    {done && <Check className="h-2.5 w-2.5 text-background" strokeWidth={3} />}
                    {active && <span className="h-1.5 w-1.5 rounded-full bg-foreground" />}
                  </span>
                  <span className={done || active ? "text-foreground" : "text-muted-foreground"}>
                    {stage}
                  </span>
                </li>
              );
            })}
          </ol>
        </>
      )}
    </section>
  );
}

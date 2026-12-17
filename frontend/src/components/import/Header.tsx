export function LogoMark() {
  return (
    <svg viewBox="0 0 32 32" className="h-6 w-6" aria-hidden="true">
      <rect width="32" height="32" rx="8" className="fill-foreground" />
      <rect x="9" y="17" width="3.5" height="7" rx="1" className="fill-background" />
      <rect x="14.25" y="12" width="3.5" height="12" rx="1" className="fill-background" />
      <rect x="19.5" y="8" width="3.5" height="16" rx="1" className="fill-background" />
    </svg>
  );
}

interface HeaderProps {
  activeTab?: "import" | "overview" | undefined;
  onTabChange?: ((tab: "import" | "overview") => void) | undefined;
  pendingReviews?: number | undefined;
}

export function Header({ activeTab = "import", onTabChange, pendingReviews }: HeaderProps = {}) {
  return (
    <header className="border-b border-border bg-surface">
      <div className="mx-auto flex h-14 max-w-[1080px] items-center justify-between gap-4 px-5 sm:px-8">
        <div className="flex items-center gap-2.5">
          <LogoMark />
          <span className="text-sm font-semibold tracking-[0.18em]">OOTA CFO</span>
        </div>

        {onTabChange && (
          <nav
            aria-label="Workspace views"
            className="flex items-center gap-1 rounded-lg border border-border bg-background p-1"
          >
            <button
              type="button"
              onClick={() => onTabChange("import")}
              aria-pressed={activeTab === "import"}
              className={`rounded-md px-3 py-1 text-xs font-medium transition-colors ${
                activeTab === "import"
                  ? "bg-foreground text-background"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              Data Import
            </button>
            <button
              type="button"
              onClick={() => onTabChange("overview")}
              aria-pressed={activeTab === "overview"}
              className={`inline-flex items-center gap-1.5 rounded-md px-3 py-1 text-xs font-medium transition-colors ${
                activeTab === "overview"
                  ? "bg-foreground text-background"
                  : "text-muted-foreground hover:text-foreground"
              }`}
            >
              <span>CFO Overview</span>
              {typeof pendingReviews === "number" && pendingReviews > 0 && (
                <span className="rounded-full bg-amber-500 px-1.5 py-0.2 text-[10px] font-semibold text-white">
                  {pendingReviews}
                </span>
              )}
            </button>
          </nav>
        )}

        <div className="hidden items-center gap-4 text-xs text-muted-foreground sm:flex">
          <span>{activeTab === "overview" ? "Financial Analytics" : "Data Management"}</span>
          <span className="h-3 w-px bg-border" />
          <span className="flex items-center gap-1.5">
            <span className="h-1.5 w-1.5 rounded-full bg-foreground" />
            System ready
          </span>
        </div>
      </div>
    </header>
  );
}

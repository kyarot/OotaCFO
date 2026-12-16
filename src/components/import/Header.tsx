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

export function Header() {
  return (
    <header className="border-b border-border bg-surface">
      <div className="mx-auto flex h-14 max-w-[1080px] items-center justify-between px-5 sm:px-8">
        <div className="flex items-center gap-2.5">
          <LogoMark />
          <span className="text-sm font-semibold tracking-[0.18em]">OOTA CFO</span>
        </div>
        <div className="flex items-center gap-4 text-xs text-muted-foreground">
          <span className="hidden sm:inline">Data Management</span>
          <span className="hidden h-3 w-px bg-border sm:inline-block" />
          <span className="flex items-center gap-1.5">
            <span className="h-1.5 w-1.5 rounded-full bg-foreground" />
            System ready
          </span>
        </div>
      </div>
    </header>
  );
}

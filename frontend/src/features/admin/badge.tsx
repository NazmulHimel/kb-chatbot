const TONES = {
  good: "bg-emerald-100 text-emerald-900",
  bad: "bg-destructive/10 text-destructive",
  busy: "bg-amber-100 text-amber-900",
  plain: "bg-muted text-muted-foreground",
};

export function Badge({ tone, children }: { tone: keyof typeof TONES; children: React.ReactNode }) {
  return (
    <span className={`shrink-0 rounded-full px-2 py-0.5 text-xs font-medium ${TONES[tone]}`}>
      {children}
    </span>
  );
}

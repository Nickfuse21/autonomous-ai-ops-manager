export function Pill({ tone, children }: { tone: string; children: React.ReactNode }) {
  return <span className={`pill tone-${tone}`}>{children}</span>;
}

export function Dot({ tone }: { tone: string }) {
  return <span className={`dot tone-${tone}`} />;
}

export interface SparklineProps {
  /** Daily % in tenths from the API's history, oldest first; null = no data that day. */
  points: (number | null)[];
  target: number;
  label: string;
  width?: number;
  height?: number;
}

export const PAD_TENTHS = 20; // 2 percentage points above and below the data

/** UI-UX §4.5, §7: inline SVG, no chart library; the target as a dashed line. The
    vertical scale spans the data and the target with a little room, not 0–100%, so a
    few points of change are visible. */
export function Sparkline({ points, target, label, width = 240, height = 48 }: SparklineProps) {
  const step = points.length > 1 ? width / (points.length - 1) : 0;
  const values = [...points.filter((p): p is number => p !== null), target * 10];
  const lo = Math.max(0, Math.min(...values) - PAD_TENTHS);
  const hi = Math.min(1000, Math.max(...values) + PAD_TENTHS);
  const span = Math.max(1, hi - lo);
  const y = (tenths: number) => height - ((tenths - lo) / span) * height;
  const segments: string[] = [];
  let current: string[] = [];
  points.forEach((p, i) => {
    if (p === null) {
      if (current.length > 0) segments.push(current.join(" "));
      current = [];
      return;
    }
    current.push(`${(i * step).toFixed(1)},${y(p).toFixed(1)}`);
  });
  if (current.length > 0) segments.push(current.join(" "));
  const ty = y(target * 10).toFixed(1);
  return (
    <svg
      role="img"
      aria-label={label}
      viewBox={`0 0 ${String(width)} ${String(height)}`}
      width={width}
      height={height}
      className="overflow-visible"
    >
      <line
        x1={0}
        x2={width}
        y1={ty}
        y2={ty}
        stroke="var(--color-text-muted)"
        strokeDasharray="4 4"
        strokeWidth={1}
      />
      {segments.map((pts) => (
        <polyline
          key={pts}
          points={pts}
          fill="none"
          stroke="var(--color-primary)"
          strokeWidth={2}
          strokeLinejoin="round"
          strokeLinecap="round"
        />
      ))}
    </svg>
  );
}

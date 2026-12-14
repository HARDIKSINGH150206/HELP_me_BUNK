export interface SparklineProps {
  /** Daily % in tenths from the API's history, oldest first; null = no data that day. */
  points: (number | null)[];
  target: number;
  label: string;
  width?: number;
  height?: number;
}

/** UI-UX §4.5, §7: inline SVG, no chart library; the target as a dashed line. */
export function Sparkline({ points, target, label, width = 240, height = 48 }: SparklineProps) {
  const step = points.length > 1 ? width / (points.length - 1) : 0;
  const y = (tenths: number) => height - (tenths / 1000) * height;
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

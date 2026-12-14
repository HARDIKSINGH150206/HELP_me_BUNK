// Display-only formatting of API values. No attendance maths here (CLAUDE.md hard
// rule 3): percentages, counts and statuses come from the API as they are.

const IST = "Asia/Kolkata";

/** `2026-10-05T10:30:00+05:30` → `10:30 AM` (IST, UI-UX §4.4). */
export function timeIst(iso: string): string {
  return new Intl.DateTimeFormat("en-IN", {
    timeZone: IST,
    hour: "numeric",
    minute: "2-digit",
    hour12: true,
  })
    .format(new Date(iso))
    .toUpperCase();
}

/** `2026-10-05T09:00:00+05:30` → `09:00` (IST, 24-hour, for class times). */
export function clockIst(iso: string): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: IST,
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  }).format(new Date(iso));
}

/** Whole hours between `iso` and `now` (for "Data is 7 hours old"). */
export function hoursSince(iso: string, now: Date = new Date()): number {
  return Math.max(0, Math.floor((now.getTime() - new Date(iso).getTime()) / 3_600_000));
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${String(n)} ${n === 1 ? one : many}`;
}

/** The subject card's action line (UI-UX §4.4), from the API's fields. */
export function actionLine(
  status: "OK" | "EDGE" | "BELOW" | "NO_CLASSES",
  canSkip: number,
  mustAttend: number,
  target: number,
): string {
  switch (status) {
    case "OK":
      return `Can skip ${String(canSkip)}`;
    case "EDGE":
      return "No skips left";
    case "BELOW":
      return `Attend ${String(mustAttend)} more to get back to ${String(target)}%`;
    case "NO_CLASSES":
      return "No classes yet";
  }
}

/** Today's date in IST as YYYY-MM-DD. */
export function todayIst(now: Date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: IST }).format(now);
}

/** `2026-10-05` + 6 → `2026-10-11` (calendar arithmetic on dates, not attendance). */
export function addDays(day: string, days: number): string {
  const d = new Date(`${day}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + days);
  return d.toISOString().slice(0, 10);
}

/** `2026-10-05` → `Mon 5 Oct`. */
export function dayLabel(day: string): string {
  const d = new Date(`${day}T00:00:00Z`);
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "UTC",
    weekday: "short",
    day: "numeric",
    month: "short",
  })
    .format(d)
    .replace(",", "");
}

/** `2026-10-05T09:00:00+05:30` → its IST date, YYYY-MM-DD. */
export function dateIst(iso: string): string {
  return todayIst(new Date(iso));
}

/** `2026-10-05` → `5 Oct` (UI-UX §9 "Pick dates between 1 Aug and 15 Dec."). */
export function dayMonth(day: string): string {
  return new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "numeric", month: "short" }).format(
    new Date(`${day}T00:00:00Z`),
  );
}

/** Days from `from` to `to`, both included (date arithmetic, not attendance). */
export function daysInclusive(from: string, to: string): number {
  return (Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000 + 1;
}

/** The API's percentage string as shown: `"74.3"` → `74.3%`, `"—"` (no classes) → `-`.
    The API sends the number without a sign (BR-03); only the sign is added here. */
export function percentLabel(value: string): string {
  return value === "—" || value === "" ? "-" : `${value}%`;
}

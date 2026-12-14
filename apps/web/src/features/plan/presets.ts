// The Plan screen's quick choices (UI-UX §4.6). Same ranges as the bot's /plan
// buttons (A-61): today; tomorrow; today and the next two days; today to Sunday.
import { addDays } from "@/lib/format";

export type Preset = "today" | "tomorrow" | "next3" | "week";

export const PRESETS: { key: Preset; label: string }[] = [
  { key: "today", label: "Today" },
  { key: "tomorrow", label: "Tomorrow" },
  { key: "next3", label: "Next 3 days" },
  { key: "week", label: "This week" },
];

export function presetRange(preset: Preset, today: string): { from: string; to: string } {
  switch (preset) {
    case "today":
      return { from: today, to: today };
    case "tomorrow":
      return { from: addDays(today, 1), to: addDays(today, 1) };
    case "next3":
      return { from: today, to: addDays(today, 2) };
    case "week": {
      const weekday = (new Date(`${today}T00:00:00Z`).getUTCDay() + 6) % 7; // Monday = 0
      return { from: today, to: addDays(today, 6 - weekday) };
    }
  }
}

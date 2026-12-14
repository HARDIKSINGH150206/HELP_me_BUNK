import { CalendarOff, Check, X } from "lucide-react";

import type { Today } from "@/api/types";
import { clockIst } from "@/lib/format";

const chip =
  "inline-flex shrink-0 items-center gap-2 rounded-full border border-border bg-surface px-3 py-2 text-small";

/** UI-UX §4.4: today's classes in time order, each Safe to skip or Attend. Scrolls
    sideways and is reachable by keyboard (§7). Marks come from the API (BR-11). */
export function TodayStrip({ today }: { today: Today }) {
  let content;
  if (today.holiday !== null) {
    content = (
      <li className={chip}>
        <CalendarOff aria-hidden="true" size={20} />
        Holiday: {today.holiday}
      </li>
    );
  } else if (today.classes.length === 0) {
    content = <li className={chip}>No classes today</li>;
  } else {
    content = today.classes.map((c) => (
      <li key={`${c.starts_at}-${c.course_code}`} className={chip}>
        <span className="font-semibold">{clockIst(c.starts_at)}</span>
        <span className="max-w-40 truncate">{c.name ?? c.course_code}</span>
        {c.safe_to_skip === true ? (
          <span className="inline-flex items-center gap-1 text-ok">
            <Check aria-hidden="true" size={16} />
            Safe to skip
          </span>
        ) : null}
        {c.safe_to_skip === false ? (
          <span className="inline-flex items-center gap-1 text-below">
            <X aria-hidden="true" size={16} />
            Attend
          </span>
        ) : null}
      </li>
    ));
  }
  return (
    <section aria-label="Today's classes" tabIndex={0} className="overflow-x-auto rounded-card py-1">
      <ul className="flex gap-2">{content}</ul>
    </section>
  );
}

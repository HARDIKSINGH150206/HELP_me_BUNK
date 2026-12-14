// Dev-only gallery of the component library (P7-01), at /dev/components when
// running `pnpm dev`. Never part of a production build (router.tsx).
import { Inbox } from "lucide-react";
import { useState } from "react";

import type { Simulated, Subject, Today } from "@/api/types";
import {
  Banner,
  Button,
  Checkbox,
  type DateRange,
  DateRangePicker,
  Dialog,
  EmptyState,
  FreshnessBar,
  PasswordField,
  ResultsTable,
  Sparkline,
  StatusChip,
  StepIndicator,
  Stepper,
  SubjectCard,
  SubjectCardSkeleton,
  TextField,
  TodayStrip,
  useToast,
} from "@/components";
import { usePageTitle } from "@/lib/usePageTitle";
import { type ThemeChoice, useTheme } from "@/lib/theme";

// Invented sample data, shaped like the API's responses.
const SUBJECT: Subject = {
  subject_id: "00000000-0000-0000-0000-000000000001",
  course_code: "CS501",
  name: "Operating Systems",
  present: 26,
  total: 35,
  percent: "74.3%",
  percent_tenths: 743,
  status: "BELOW",
  can_skip_now: 0,
  must_attend: 1,
};
const TODAY: Today = {
  day: "2026-10-05",
  holiday: null,
  classes: [
    {
      starts_at: "2026-10-05T09:00:00+05:30",
      ends_at: "2026-10-05T10:00:00+05:30",
      course_code: "CS501",
      subject_id: SUBJECT.subject_id,
      name: "Operating Systems",
      safe_to_skip: false,
      subject_status: "BELOW",
    },
    {
      starts_at: "2026-10-05T11:00:00+05:30",
      ends_at: "2026-10-05T12:00:00+05:30",
      course_code: "CS502",
      subject_id: "00000000-0000-0000-0000-000000000002",
      name: "Database Systems",
      safe_to_skip: true,
      subject_status: "OK",
    },
  ],
};
const RESULT: Simulated = {
  subject_id: SUBJECT.subject_id,
  course_code: "CS501",
  name: "Operating Systems",
  classes_missed: 2,
  before_percent: "74.3%",
  before_tenths: 743,
  after_percent: "70.3%",
  after_tenths: 703,
  present_after: 26,
  total_after: 37,
  status_after: "BELOW",
  can_skip_after: 0,
  must_attend_after: 7,
  recovery_possible: true,
  estimated: true,
};

export function Components() {
  usePageTitle("Components");
  const [theme, setTheme] = useTheme();
  const [count, setCount] = useState(1);
  const [range, setRange] = useState<DateRange>({ from: "", to: "" });
  const [open, setOpen] = useState(false);
  const toast = useToast();
  return (
    <div className="flex flex-col gap-8">
      <h1 className="text-h1">Components</h1>
      <label className="flex items-center gap-2 text-small">
        Theme
        <select
          value={theme}
          onChange={(e) => {
            setTheme(e.currentTarget.value as ThemeChoice);
          }}
          className="min-h-11 rounded-input border border-border bg-surface px-2"
        >
          <option value="system">System</option>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
        </select>
      </label>
      <div className="flex flex-wrap gap-2">
        <Button>Primary</Button>
        <Button variant="secondary">Secondary</Button>
        <Button variant="danger">Danger</Button>
        <Button variant="ghost">Ghost</Button>
        <Button loading>Saving</Button>
      </div>
      <TextField label="Username" helper="3–32 characters" />
      <PasswordField label="Password" error="Too short" />
      <Checkbox label="I agree to the privacy notice" />
      <Stepper label="Skip next" value={count} min={1} max={10} onChange={setCount} unit="class(es)" />
      <DateRangePicker value={range} onChange={setRange} min="2026-08-01" max="2026-12-15" />
      <div className="flex flex-wrap gap-2">
        <StatusChip status="OK" />
        <StatusChip status="EDGE" />
        <StatusChip status="BELOW" />
        <StatusChip status="NO_CLASSES" />
      </div>
      <SubjectCard subject={SUBJECT} target={75} />
      <SubjectCardSkeleton />
      <FreshnessBar state={{ kind: "normal", updatedAt: "10:30 AM" }} onRefresh={() => undefined} />
      <FreshnessBar state={{ kind: "syncing" }} />
      <FreshnessBar state={{ kind: "stale", hours: 7 }} onRefresh={() => undefined} />
      <FreshnessBar state={{ kind: "erp_down" }} />
      <FreshnessBar state={{ kind: "session_expired" }} onEnterPassword={() => undefined} />
      <TodayStrip today={TODAY} />
      <ResultsTable results={[RESULT]} />
      <Sparkline points={[780, 770, null, 760, 743]} target={75} label="Attendance history" />
      <StepIndicator steps={["How it works", "Link ERP", "Telegram"]} current={1} />
      <Banner tone="info">Info banner</Banner>
      <Banner tone="warning">Warning banner</Banner>
      <Banner tone="error">Error banner</Banner>
      <EmptyState icon={Inbox} message="No subjects found for this semester yet." />
      <div className="flex gap-2">
        <Button
          variant="secondary"
          onClick={() => {
            setOpen(true);
          }}
        >
          Open dialog
        </Button>
        <Button
          variant="secondary"
          onClick={() => {
            toast("Saved");
          }}
        >
          Show toast
        </Button>
      </div>
      <Dialog
        open={open}
        title="Disconnect Telegram?"
        onClose={() => {
          setOpen(false);
        }}
      >
        <p className="text-body">You&apos;ll stop getting messages until you connect again.</p>
      </Dialog>
    </div>
  );
}

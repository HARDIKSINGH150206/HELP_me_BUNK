import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { api } from "@/api/client";
import { ApiError, unwrap } from "@/api/errors";
import type { components } from "@/api/schema";
import {
  Banner,
  Button,
  DateRangePicker,
  Dialog,
  ErrorSummary,
  Skeleton,
  Stepper,
  TextField,
  useToast,
} from "@/components";
import { useMe } from "@/features/auth/session";
import { dateIst, dayLabel, timeIst } from "@/lib/format";
import { usePageTitle } from "@/lib/usePageTitle";

type Term = components["schemas"]["TermOut"];

export const HEALTH_REFRESH_MS = 30_000;
const TERMS_KEY = ["admin", "terms"] as const;
const CIRCUIT: Record<string, string> = {
  closed: "Closed (ERP OK)",
  open: "Open (ERP calls paused)",
  half_open: "Half-open (testing the ERP)",
};

/** UI-UX §4.9: health totals and academic terms. Admins only (AUTHZ-03); never any
    per-user data. */
export function Admin() {
  usePageTitle("Admin");
  const me = useMe();
  if (me.data && !me.data.is_admin) {
    return (
      <>
        <h1 className="text-h1">Admin</h1>
        <Banner tone="error">You can&apos;t open this page.</Banner>
      </>
    );
  }
  return (
    <div className="flex flex-col gap-8">
      <h1 className="text-h1">Admin</h1>
      <Health />
      <Terms />
    </div>
  );
}

function Tile({ label, value, detail }: { label: string; value: string; detail?: string }) {
  return (
    <div className="rounded-card border border-border bg-surface p-4">
      <p className="text-small text-text-muted">{label}</p>
      <p className="text-h1">{value}</p>
      {detail ? <p className="text-small text-text-muted">{detail}</p> : null}
    </div>
  );
}

function Health() {
  const health = useQuery({
    queryKey: ["admin", "health"],
    queryFn: () => unwrap(api.GET("/api/v1/admin/health")),
    refetchInterval: HEALTH_REFRESH_MS,
  });
  const h = health.data;
  const queues = h ? Object.entries(h.queue_depth) : [];
  const total = queues.reduce((n, [, depth]) => n + depth, 0);
  const failures = h ? Object.entries(h.failures_by_code).sort((a, b) => b[1] - a[1]) : [];
  return (
    <section aria-labelledby="health" className="flex flex-col gap-4">
      <h2 id="health" className="text-h2">
        Health
      </h2>
      {health.isError ? <Banner tone="error">Couldn&apos;t load health.</Banner> : null}
      {!h ? (
        <Skeleton className="h-24 w-full" />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Tile
              label="Queue depth"
              value={String(total)}
              detail={queues.map(([q, n]) => `${q} ${String(n)}`).join(" · ")}
            />
            <Tile
              label="Sync success, last hour"
              value={
                h.success_rate_tenths === null
                  ? "-"
                  : `${(h.success_rate_tenths / 10).toFixed(1)}%`
              }
              detail={`${String(h.succeeded_last_hour)} ok · ${String(h.failed_last_hour)} failed`}
            />
            <Tile label="Circuit" value={h.circuit} detail={CIRCUIT[h.circuit] ?? h.circuit} />
            <Tile
              label="Linked users"
              value={String(h.linked_users)}
              detail={`${String(h.invalid_links)} need re-link`}
            />
          </div>
          <div>
            <h3 className="text-small font-semibold">Failures in the last hour</h3>
            {failures.length === 0 ? (
              <p className="text-small text-text-muted">None.</p>
            ) : (
              <table className="mt-1 text-left text-small">
                <thead>
                  <tr className="text-text-muted">
                    <th scope="col" className="pr-6 font-semibold">Error code</th>
                    <th scope="col" className="font-semibold">Jobs</th>
                  </tr>
                </thead>
                <tbody>
                  {failures.map(([code, n]) => (
                    <tr key={code}>
                      <td className="pr-6">{code}</td>
                      <td>{n}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
          <p className="text-small">
            Last ERP_SCHEMA_CHANGED:{" "}
            {h.last_schema_changed_at
              ? `${dayLabel(dateIst(h.last_schema_changed_at))}, ${timeIst(h.last_schema_changed_at)}`
              : "never"}
            {" · "}Sync p95: {h.sync_p95_ms === null ? "-" : `${String(h.sync_p95_ms)} ms`}
            {" · "}Unmatched calendar blocks: {h.unmatched_blocks}
          </p>
        </>
      )}
    </section>
  );
}

function useTerms() {
  return useQuery({ queryKey: TERMS_KEY, queryFn: () => unwrap(api.GET("/api/v1/admin/terms")) });
}

function termMessage(err: unknown): string {
  if (err instanceof ApiError) {
    if (err.code === "TERM_CONFLICT") return "This semester already has a term on these dates.";
    if (err.fields.ends_on === "before_starts_on") {
      return "The last working day can't be before the start.";
    }
    return err.message;
  }
  return "Something went wrong. Please try again.";
}

function Terms() {
  const terms = useTerms();
  const client = useQueryClient();
  const toast = useToast();
  const [editing, setEditing] = useState<Term | "new" | null>(null);
  const [deleting, setDeleting] = useState<Term | null>(null);
  const [holidaysFor, setHolidaysFor] = useState<string | null>(null);

  const remove = async (term: Term) => {
    try {
      await unwrap(
        api.DELETE("/api/v1/admin/terms/{term_id}", { params: { path: { term_id: term.id } } }),
      );
      await client.invalidateQueries({ queryKey: TERMS_KEY });
      toast("Term deleted");
    } catch (err) {
      toast(termMessage(err), "error");
    } finally {
      setDeleting(null);
    }
  };

  const selected = terms.data?.find((t) => t.id === holidaysFor);
  return (
    <section aria-labelledby="terms" className="flex flex-col gap-4">
      <h2 id="terms" className="text-h2">
        Academic terms
      </h2>
      <p className="text-small text-text-muted">
        Enter dates from the college&apos;s official academic calendar, once per semester.
      </p>
      {terms.isError ? <Banner tone="error">Couldn&apos;t load terms.</Banner> : null}
      {!terms.data ? <Skeleton className="h-24 w-full" /> : null}
      {terms.data?.length === 0 ? (
        <p className="text-small text-text-muted">No terms yet.</p>
      ) : null}
      {terms.data && terms.data.length > 0 ? (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-small">
            <thead>
              <tr className="border-b border-border text-text-muted">
                <th scope="col" className="py-2 pr-3 font-semibold">Semester</th>
                <th scope="col" className="py-2 pr-3 font-semibold">Starts on</th>
                <th scope="col" className="py-2 pr-3 font-semibold">Last working day</th>
                <th scope="col" className="py-2 pr-3 font-semibold">Notes</th>
                <th scope="col" className="py-2 pr-3 font-semibold">Holidays</th>
                <th scope="col" className="py-2 pr-3 font-semibold">Current</th>
                <th scope="col" className="py-2 font-semibold">
                  <span className="sr-only">Actions</span>
                </th>
              </tr>
            </thead>
            <tbody>
              {terms.data.map((t) => (
                <tr key={t.id} className="border-b border-border">
                  <th scope="row" className="py-2 pr-3 font-semibold">
                    {t.semester_no}
                  </th>
                  <td className="py-2 pr-3">{dayLabel(t.starts_on)}</td>
                  <td className="py-2 pr-3">{dayLabel(t.ends_on)}</td>
                  <td className="py-2 pr-3">{t.notes ?? ""}</td>
                  <td className="py-2 pr-3">{t.holidays.length}</td>
                  <td className="py-2 pr-3">{t.is_current ? "Yes" : "No"}</td>
                  <td className="flex flex-wrap gap-1 py-1">
                    <Button
                      variant="ghost"
                      aria-label={`Holidays for semester ${String(t.semester_no)}`}
                      onClick={() => {
                        setHolidaysFor(t.id);
                      }}
                    >
                      Holidays
                    </Button>
                    <Button
                      variant="ghost"
                      aria-label={`Edit semester ${String(t.semester_no)}`}
                      onClick={() => {
                        setEditing(t);
                      }}
                    >
                      Edit
                    </Button>
                    <Button
                      variant="ghost"
                      aria-label={`Delete semester ${String(t.semester_no)}`}
                      onClick={() => {
                        setDeleting(t);
                      }}
                    >
                      Delete
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <Button
        variant="secondary"
        className="self-start"
        onClick={() => {
          setEditing("new");
        }}
      >
        Add term
      </Button>
      {editing !== null ? (
        <TermForm
          key={editing === "new" ? "new" : editing.id}
          term={editing === "new" ? null : editing}
          onDone={() => {
            setEditing(null);
          }}
        />
      ) : null}
      {selected ? <Holidays term={selected} /> : null}
      <Dialog
        open={deleting !== null}
        title="Delete this term?"
        onClose={() => {
          setDeleting(null);
        }}
      >
        {deleting ? (
          <>
            <p className="text-body">
              Semester {deleting.semester_no}, {dayLabel(deleting.starts_on)} to{" "}
              {dayLabel(deleting.ends_on)}, and its {deleting.holidays.length} term holiday
              {deleting.holidays.length === 1 ? "" : "s"} will be deleted.
            </p>
            <div className="mt-4 flex gap-2">
              <Button variant="danger" onClick={() => void remove(deleting)}>
                Delete
              </Button>
              <Button
                variant="secondary"
                onClick={() => {
                  setDeleting(null);
                }}
              >
                Cancel
              </Button>
            </div>
          </>
        ) : null}
      </Dialog>
    </section>
  );
}

/** Add or edit a term (OPS-05): semester 1–12, dates, optional notes. */
function TermForm({ term, onDone }: { term: Term | null; onDone: () => void }) {
  const client = useQueryClient();
  const toast = useToast();
  const [semester, setSemester] = useState(term?.semester_no ?? 1);
  const [dates, setDates] = useState({ from: term?.starts_on ?? "", to: term?.ends_on ?? "" });
  const [notes, setNotes] = useState(term?.notes ?? "");
  const [error, setError] = useState<string | null>(null);
  const [attempts, setAttempts] = useState(0);
  const [busy, setBusy] = useState(false);

  const save = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    setAttempts((n) => n + 1);
    if (dates.from === "" || dates.to === "") {
      setError("Enter both dates.");
      return;
    }
    if (dates.to < dates.from) {
      setError("The last working day can't be before the start.");
      return;
    }
    setError(null);
    setBusy(true);
    const body = {
      semester_no: semester,
      starts_on: dates.from,
      ends_on: dates.to,
      notes: notes.trim() === "" ? null : notes.trim(),
    };
    try {
      if (term) {
        await unwrap(
          api.PATCH("/api/v1/admin/terms/{term_id}", { params: { path: { term_id: term.id } }, body }),
        );
      } else {
        await unwrap(api.POST("/api/v1/admin/terms", { body }));
      }
      await client.invalidateQueries({ queryKey: TERMS_KEY });
      toast("Term saved");
      onDone();
    } catch (err) {
      setError(termMessage(err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <form
      noValidate
      aria-label={term ? "Edit term" : "Add term"}
      onSubmit={(e) => void save(e)}
      className="flex flex-col gap-4 rounded-card border border-border bg-surface p-4"
    >
      <h3 className="text-h2">{term ? `Edit semester ${String(term.semester_no)}` : "Add a term"}</h3>
      <ErrorSummary errors={[]} message={error} focusKey={attempts} />
      <Stepper label="Semester" value={semester} min={1} max={12} onChange={setSemester} />
      <DateRangePicker value={dates} onChange={setDates} labels={["Starts on", "Last working day"]} />
      <TextField
        label="Notes (optional)"
        maxLength={500}
        value={notes}
        onChange={(e) => {
          setNotes(e.currentTarget.value);
        }}
      />
      <div className="flex gap-2">
        <Button type="submit" loading={busy}>
          Save term
        </Button>
        <Button variant="secondary" onClick={onDone}>
          Cancel
        </Button>
      </div>
    </form>
  );
}

/** Term holidays (OPS-06): only days the ERP calendar doesn't show. */
function Holidays({ term }: { term: Term }) {
  const client = useQueryClient();
  const toast = useToast();
  const [day, setDay] = useState("");
  const [name, setName] = useState("");
  const [error, setError] = useState<string | undefined>(undefined);

  const add = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    const trimmed = name.trim();
    if (day === "" || trimmed === "" || trimmed.length > 100) {
      setError("Enter a date in the term and a name of 1–100 characters.");
      return;
    }
    setError(undefined);
    try {
      await unwrap(
        api.POST("/api/v1/admin/terms/{term_id}/holidays", {
          params: { path: { term_id: term.id } },
          body: { day, name: trimmed },
        }),
      );
      setDay("");
      setName("");
      await client.invalidateQueries({ queryKey: TERMS_KEY });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Please try again.");
    }
  };

  const remove = async (holiday: string) => {
    try {
      await unwrap(
        api.DELETE("/api/v1/admin/terms/{term_id}/holidays/{day}", {
          params: { path: { term_id: term.id, day: holiday } },
        }),
      );
      await client.invalidateQueries({ queryKey: TERMS_KEY });
    } catch (err) {
      toast(err instanceof Error ? err.message : "Something went wrong. Please try again.", "error");
    }
  };

  return (
    <section
      aria-labelledby="holidays"
      className="flex flex-col gap-3 rounded-card border border-border bg-surface p-4"
    >
      <h3 id="holidays" className="text-h2">
        Term holidays · semester {term.semester_no}
      </h3>
      <p className="text-small text-text-muted">
        Only holidays or exam days the ERP calendar doesn&apos;t show.
      </p>
      {term.holidays.length === 0 ? (
        <p className="text-small">None.</p>
      ) : (
        <ul className="flex flex-col gap-1">
          {term.holidays.map((h) => (
            <li key={h.day} className="flex items-center justify-between gap-2 text-body">
              <span>
                {dayLabel(h.day)} · {h.name}
              </span>
              <Button
                variant="ghost"
                aria-label={`Remove ${h.name}`}
                onClick={() => void remove(h.day)}
              >
                Remove
              </Button>
            </li>
          ))}
        </ul>
      )}
      <form noValidate onSubmit={(e) => void add(e)} className="flex flex-col gap-3 sm:flex-row sm:items-end">
        <label className="flex flex-col gap-1 text-small font-semibold">
          Date
          <input
            type="date"
            value={day}
            min={term.starts_on}
            max={term.ends_on}
            onChange={(e) => {
              setDay(e.currentTarget.value);
            }}
            className="min-h-11 rounded-input border border-border bg-surface px-3 text-body font-normal"
          />
        </label>
        <TextField
          label="Name"
          maxLength={100}
          value={name}
          error={error}
          onChange={(e) => {
            setName(e.currentTarget.value);
          }}
          className="flex-1"
        />
        <Button type="submit">Add holiday</Button>
      </form>
    </section>
  );
}

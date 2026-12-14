import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { Link, useNavigate } from "react-router";

import { api } from "@/api/client";
import { ApiError, unwrap } from "@/api/errors";
import {
  Button,
  Checkbox,
  Dialog,
  PasswordField,
  Skeleton,
  Stepper,
  useToast,
} from "@/components";
import { useErpLink } from "@/features/attendance/queries";
import { ERP_LINK_KEY, ME_KEY, useMe, useResetSession } from "@/features/auth/session";
import { PasswordDialog } from "@/features/sync/PasswordDialog";
import { TelegramConnect } from "@/features/telegram/TelegramConnect";
import { timeIst } from "@/lib/format";
import { type ThemeChoice, useTheme } from "@/lib/theme";
import { usePageTitle } from "@/lib/usePageTitle";

export const TARGET_SAVE_MS = 500;

interface MeSettings { target_pct?: number; alerts_on?: boolean; briefing_on?: boolean }

function useSaveSettings() {
  const client = useQueryClient();
  const toast = useToast();
  return async (body: MeSettings) => {
    try {
      const me = await unwrap(api.PATCH("/api/v1/me/settings", { body }));
      client.setQueryData(ME_KEY, me);
      void client.invalidateQueries({ queryKey: ["attendance"] }); // the target changes every number
      toast("Saved");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Something went wrong. Please try again.", "error");
    }
  };
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  const id = `settings-${title.toLowerCase().replace(/\W+/g, "-")}`;
  return (
    <section
      aria-labelledby={id}
      className="flex flex-col gap-3 rounded-card border border-border bg-surface p-4"
    >
      <h2 id={id} className="text-h2">
        {title}
      </h2>
      {children}
    </section>
  );
}

/** UI-UX §4.7: profile, target, ERP, Telegram, appearance, your data, session. */
export function Settings() {
  usePageTitle("Settings");
  const me = useMe();
  if (!me.data) {
    return (
      <div aria-busy="true" aria-label="Loading" className="flex flex-col gap-3">
        <Skeleton className="h-8 w-1/3" />
        <Skeleton className="h-32 w-full" />
      </div>
    );
  }
  return (
    <div className="flex flex-col gap-6">
      <h1 className="text-h1">Settings</h1>
      <Section title="Profile">
        <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-body">
          <dt className="text-text-muted">Username</dt>
          <dd>{me.data.username}</dd>
          <dt className="text-text-muted">Email</dt>
          <dd>{me.data.email}</dd>
        </dl>
        {me.data.is_admin ? (
          <Link to="/admin" className="text-small text-primary underline">
            Admin page
          </Link>
        ) : null}
      </Section>
      <Target value={me.data.target_pct} />
      <Erp />
      <Telegram telegram={me.data.telegram} />
      <Appearance />
      <YourData />
      <Session />
    </div>
  );
}

/** Stepper 50–95; saved half a second after the last change (ATT-06). */
function Target({ value }: { value: number }) {
  const [target, setTarget] = useState(value);
  const save = useSaveSettings();
  const first = useRef(true);
  useEffect(() => {
    if (first.current) {
      first.current = false;
      return;
    }
    const timer = setTimeout(() => void save({ target_pct: target }), TARGET_SAVE_MS);
    return () => {
      clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps -- save only when the value changes
  }, [target]);
  return (
    <Section title="Attendance target">
      <Stepper label="Target" value={target} min={50} max={95} onChange={setTarget} unit="%" />
      <p className="text-small text-text-muted">Your college rule is 75%.</p>
    </Section>
  );
}

function Erp() {
  const link = useErpLink();
  const client = useQueryClient();
  const toast = useToast();
  const navigate = useNavigate();
  const [refreshing, setRefreshing] = useState(false);
  const [unlinking, setUnlinking] = useState(false);
  const [busy, setBusy] = useState(false);

  const unlink = async () => {
    setBusy(true);
    try {
      await unwrap(api.DELETE("/api/v1/erp/link"));
      client.removeQueries({ queryKey: ["attendance"] });
      await client.invalidateQueries({ queryKey: ERP_LINK_KEY });
      await navigate("/onboarding");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Something went wrong. Please try again.", "error");
    } finally {
      setBusy(false);
      setUnlinking(false);
    }
  };

  const data = link.data;
  return (
    <Section title="ERP">
      {!data ? <Skeleton className="h-5 w-1/2" /> : null}
      {data?.status === "invalid" ? (
        <p className="text-body text-below">Needs re-link</p>
      ) : null}
      {data?.status === "active" ? (
        <p className="text-body">
          Linked
          {data.last_synced_at ? ` · last synced ${timeIst(data.last_synced_at)}` : null}
        </p>
      ) : null}
      <div className="flex flex-wrap gap-2">
        {data?.credential_mode === "token_only" ? (
          <Button
            variant="secondary"
            onClick={() => {
              setRefreshing(true);
            }}
          >
            Refresh from ERP
          </Button>
        ) : null}
        <Button
          variant="danger"
          onClick={() => {
            setUnlinking(true);
          }}
        >
          Unlink
        </Button>
      </div>
      <PasswordDialog
        open={refreshing}
        onClose={() => {
          setRefreshing(false);
        }}
        onSubmit={async (password) => {
          await unwrap(api.POST("/api/v1/erp/refresh", { body: { erp_password: password } }));
          void client.invalidateQueries({ queryKey: ERP_LINK_KEY });
          toast("Refreshing from the ERP…");
        }}
      />
      <Dialog
        open={unlinking}
        title="Unlink your ERP account?"
        onClose={() => {
          setUnlinking(false);
        }}
      >
        <p className="text-body">
          This deletes your subjects, attendance and class calendar from this app. You can link
          again at any time.
        </p>
        <div className="mt-4 flex flex-wrap gap-2">
          <Button variant="danger" loading={busy} onClick={() => void unlink()}>
            Unlink
          </Button>
          <Button
            variant="secondary"
            onClick={() => {
              setUnlinking(false);
            }}
          >
            Cancel
          </Button>
        </div>
      </Dialog>
    </Section>
  );
}

type TelegramState = { active: boolean; alerts_on: boolean; briefing_on: boolean } | null;

function Telegram({ telegram }: { telegram: TelegramState }) {
  const save = useSaveSettings();
  const client = useQueryClient();
  const toast = useToast();
  const [connecting, setConnecting] = useState(false);

  const disconnect = async () => {
    try {
      await unwrap(api.DELETE("/api/v1/telegram/link"));
      await client.invalidateQueries({ queryKey: ME_KEY });
      toast("Telegram disconnected");
    } catch (err) {
      toast(err instanceof Error ? err.message : "Something went wrong. Please try again.", "error");
    }
  };

  if (telegram === null) {
    return (
      <Section title="Telegram">
        {connecting ? (
          <TelegramConnect />
        ) : (
          <Button
            onClick={() => {
              setConnecting(true);
            }}
            className="self-start"
          >
            Connect
          </Button>
        )}
      </Section>
    );
  }
  return (
    <Section title="Telegram">
      <p className="text-body">Connected</p>
      <Checkbox
        label="Alerts"
        checked={telegram.alerts_on}
        onChange={(e) => void save({ alerts_on: e.currentTarget.checked })}
      />
      <Checkbox
        label="Morning briefing (07:30)"
        checked={telegram.briefing_on}
        onChange={(e) => void save({ briefing_on: e.currentTarget.checked })}
      />
      <Button variant="secondary" onClick={() => void disconnect()} className="self-start">
        Disconnect
      </Button>
    </Section>
  );
}

function Appearance() {
  const [theme, setTheme] = useTheme();
  return (
    <Section title="Appearance">
      <label className="flex flex-col gap-1 text-small font-semibold">
        Theme
        <select
          value={theme}
          onChange={(e) => {
            setTheme(e.currentTarget.value as ThemeChoice);
          }}
          className="min-h-11 max-w-60 rounded-input border border-border bg-surface px-3 text-body font-normal"
        >
          <option value="system">Same as my device</option>
          <option value="light">Light</option>
          <option value="dark">Dark</option>
        </select>
      </label>
    </Section>
  );
}

function YourData() {
  const toast = useToast();
  const resetSession = useResetSession();
  const navigate = useNavigate();
  const [deleting, setDeleting] = useState(false);
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | undefined>(undefined);
  const [busy, setBusy] = useState(false);
  const [downloading, setDownloading] = useState(false);

  /** GET /me/export as a file (ACC-01). */
  const download = async () => {
    setDownloading(true);
    try {
      const response = await fetch("/api/v1/me/export", { credentials: "same-origin" });
      if (!response.ok) {
        const body = (await response.json().catch(() => ({}))) as { error?: { message?: string } };
        throw new Error(body.error?.message ?? "Something went wrong. Please try again.");
      }
      const url = URL.createObjectURL(await response.blob());
      const a = document.createElement("a");
      a.href = url;
      a.download = "my-data.json";
      a.click();
      URL.revokeObjectURL(url);
    } catch (err) {
      toast(err instanceof Error ? err.message : "Something went wrong. Please try again.", "error");
    } finally {
      setDownloading(false);
    }
  };

  const remove = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (password === "") return;
    setBusy(true);
    try {
      await unwrap(api.DELETE("/api/v1/me", { body: { password } }));
      await resetSession();
      await navigate("/login", { replace: true, state: { notice: "Your account has been deleted." } });
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong. Please try again.");
    } finally {
      setBusy(false);
    }
  };

  const close = () => {
    setDeleting(false);
    setPassword("");
    setError(undefined);
  };
  return (
    <Section title="Your data">
      <div className="flex flex-wrap gap-2">
        <Button variant="secondary" loading={downloading} onClick={() => void download()}>
          Download my data
        </Button>
        <Button
          variant="danger"
          onClick={() => {
            setDeleting(true);
          }}
        >
          Delete account
        </Button>
      </div>
      <Link to="/privacy" className="text-small text-primary underline">
        Privacy notice
      </Link>
      <Dialog open={deleting} title="Delete your account?" onClose={close}>
        <form noValidate onSubmit={(e) => void remove(e)} className="flex flex-col gap-4">
          <p className="text-body">
            Your ERP data and Telegram link are deleted now, and you&apos;re logged out everywhere.
            Everything else is deleted within 7 days. This can&apos;t be undone.
          </p>
          <PasswordField
            label="Your password"
            autoComplete="current-password"
            value={password}
            error={error}
            onChange={(e) => {
              setPassword(e.currentTarget.value);
            }}
          />
          <Button type="submit" variant="danger" loading={busy} disabled={password === ""}>
            Delete account
          </Button>
        </form>
      </Dialog>
    </Section>
  );
}

function Session() {
  const resetSession = useResetSession();
  const navigate = useNavigate();
  const toast = useToast();
  const logout = async () => {
    try {
      await unwrap(api.POST("/api/v1/auth/logout"));
    } catch (err) {
      if (!(err instanceof ApiError && err.status === 401)) {
        toast("Something went wrong. Please try again.", "error");
        return;
      }
    }
    await resetSession();
    await navigate("/login", { replace: true });
  };
  return (
    <Section title="Session">
      <Button variant="secondary" onClick={() => void logout()} className="self-start">
        Log out
      </Button>
    </Section>
  );
}

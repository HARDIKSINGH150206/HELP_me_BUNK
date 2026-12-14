import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, Circle, Loader2, Send } from "lucide-react";
import { QRCodeSVG } from "qrcode.react";
import { useEffect, useState } from "react";
import { Link, useNavigate } from "react-router";

import { api } from "@/api/client";
import { ApiError, unwrap } from "@/api/errors";
import {
  Banner,
  Button,
  Checkbox,
  ErrorSummary,
  PasswordField,
  Skeleton,
  StepIndicator,
  TextField,
} from "@/components";
import { ERP_LINK_KEY, ME_KEY, useMe } from "@/features/auth/session";
import { linkFailure, WRONG_ERP } from "@/features/onboarding/messages";
import { useJob } from "@/features/onboarding/useJob";
import { cx } from "@/lib/cx";
import { usePageTitle } from "@/lib/usePageTitle";

const STEPS = ["How it works", "Link ERP", "Telegram"];
export const CONSENT =
  "I agree that HELP-me-BUNK may sign in to the ERP on my behalf to read my attendance and class calendar, as described in the privacy notice.";
const PROGRESS = ["Signing in to the ERP", "Reading attendance", "Reading your class calendar", "Done"];
export const TELEGRAM_POLL_MS = 3000;
const CLEAR_PASSWORD_AFTER = 3; // UI-UX §9

/** UI-UX §4.3: how it works → link ERP → connect Telegram. */
export function Onboarding() {
  usePageTitle("Set up");
  const navigate = useNavigate();
  const me = useMe();
  const link = useQuery({
    queryKey: ERP_LINK_KEY,
    queryFn: () => unwrap(api.GET("/api/v1/erp/link")),
  });
  const [chosen, setStep] = useState<number | null>(null);

  // Where to start: an already linked ERP skips to Telegram, or to the dashboard
  // when Telegram is connected too; a link job still running resumes its progress.
  const finished = chosen === null && link.data?.linked === true && Boolean(me.data?.telegram);
  let start: number | null = null;
  if (link.data && me.data !== undefined && !finished) {
    start = link.data.linked ? 2 : link.data.pending_job_id ? 1 : 0;
  }
  const step = chosen ?? start;
  useEffect(() => {
    if (finished) void navigate("/dashboard", { replace: true });
  }, [finished, navigate]);

  if (link.isError) return <Banner tone="error">Something went wrong. Please try again.</Banner>;
  if (step === null || !link.data) {
    return (
      <div aria-busy="true" aria-label="Loading" className="flex flex-col gap-3">
        <Skeleton className="h-8 w-1/2" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }
  return (
    <div className="mx-auto flex max-w-[560px] flex-col gap-6">
      <StepIndicator steps={STEPS} current={step} />
      {step === 0 ? (
        <HowItWorks
          tokenOnly={link.data.credential_mode === "token_only"}
          onContinue={() => {
            setStep(1);
          }}
        />
      ) : null}
      {step === 1 ? (
        <LinkErp
          resumeJob={link.data.pending_job_id}
          onLinked={() => {
            setStep(2);
          }}
        />
      ) : null}
      {step === 2 ? <ConnectTelegram /> : null}
    </div>
  );
}

function HowItWorks({ tokenOnly, onContinue }: { tokenOnly: boolean; onContinue: () => void }) {
  return (
    <section aria-labelledby="how" className="flex flex-col gap-4">
      <h1 id="how" className="text-h1">
        How it works
      </h1>
      <ol className="flex list-decimal flex-col gap-2 pl-6 text-body">
        <li>We read your attendance and class calendar from the college ERP.</li>
        <li>We work out, for each subject, how many classes you can safely skip.</li>
        <li>You get the answers here and in Telegram.</li>
      </ol>
      <div className="rounded-card border border-border bg-surface p-4 text-small">
        <h2 className="text-h2">Your privacy</h2>
        <ul className="mt-2 flex list-disc flex-col gap-1 pl-5">
          <li>We store your subjects, attendance counts and class times.</li>
          <li>We never read your marks, fees or results.</li>
          {tokenOnly ? <li>We don&apos;t keep your ERP password.</li> : null}
          <li>You can download or delete everything in Settings at any time.</li>
        </ul>
        <Link to="/privacy" className="mt-2 inline-block text-primary underline">
          Read the privacy notice
        </Link>
      </div>
      <Button onClick={onContinue}>Continue</Button>
    </section>
  );
}

function LinkErp({ resumeJob, onLinked }: { resumeJob: string | null; onLinked: () => void }) {
  const client = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [consent, setConsent] = useState(false);
  const [jobId, setJobId] = useState<string | null>(resumeJob);
  const [error, setError] = useState<string | null>(null);
  const [attempts, setAttempts] = useState(0);
  const [wrong, setWrong] = useState(0);
  const [sending, setSending] = useState(false);

  const fail = (message: string, wrongCredentials: boolean) => {
    setJobId(null);
    setError(message);
    setAttempts((n) => n + 1);
    if (wrongCredentials) {
      const count = wrong + 1;
      setWrong(count);
      if (count >= CLEAR_PASSWORD_AFTER) setPassword("");
    }
  };

  const submit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (!consent) return;
    setError(null);
    setSending(true);
    try {
      const { job_id } = await unwrap(
        api.POST("/api/v1/erp/link", {
          body: { erp_username: username.trim(), erp_password: password, consent: true },
        }),
      );
      setJobId(job_id);
    } catch (err) {
      if (err instanceof ApiError && err.code === "ERP_ALREADY_LINKED") {
        onLinked();
        return;
      }
      fail(err instanceof Error ? err.message : "Something went wrong. Please try again.", false);
    } finally {
      setSending(false);
    }
  };

  if (jobId !== null) {
    return (
      <LinkProgress
        jobId={jobId}
        onDone={() => {
          void client.invalidateQueries({ queryKey: ERP_LINK_KEY });
          onLinked();
        }}
        onFailed={(code) => {
          fail(linkFailure(code), code === "ERP_AUTH_INVALID");
        }}
      />
    );
  }
  return (
    <section aria-labelledby="link" className="flex flex-col gap-4">
      <h1 id="link" className="text-h1">
        Link your ERP account
      </h1>
      <form noValidate onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
        <ErrorSummary errors={[]} message={error} focusKey={attempts} />
        <TextField
          id="erp_username"
          label="ERP username"
          autoComplete="off"
          value={username}
          onChange={(e) => {
            setUsername(e.currentTarget.value);
          }}
          error={error === WRONG_ERP ? WRONG_ERP : undefined}
        />
        <PasswordField
          id="erp_password"
          label="ERP password"
          autoComplete="off"
          value={password}
          onChange={(e) => {
            setPassword(e.currentTarget.value);
          }}
        />
        <Checkbox
          label={CONSENT}
          checked={consent}
          onChange={(e) => {
            setConsent(e.currentTarget.checked);
          }}
        />
        {!consent ? <p className="text-small text-text-muted">Tick the box to continue.</p> : null}
        <Button
          type="submit"
          loading={sending}
          disabled={!consent || username.trim() === "" || password === ""}
        >
          Link ERP
        </Button>
      </form>
    </section>
  );
}

/** The progress panel (UI-UX §4.3). The API reports only queued, running, succeeded
    or failed, so the first step is shown working until the job ends (A-68). */
function LinkProgress({
  jobId,
  onDone,
  onFailed,
}: {
  jobId: string;
  onDone: () => void;
  onFailed: (code: string | null) => void;
}) {
  const job = useJob(jobId);
  useEffect(() => {
    if (job?.state === "succeeded") onDone();
    if (job?.state === "failed") onFailed(job.code);
    if (job?.state === "timeout") onFailed("JOB_TIMEOUT");
  }, [job, onDone, onFailed]);
  const done = job?.state === "succeeded";
  return (
    <section aria-labelledby="linking" className="flex flex-col gap-4">
      <h1 id="linking" className="text-h1">
        Linking your ERP account
      </h1>
      <ol role="status" className="flex flex-col gap-3 rounded-card border border-border bg-surface p-4">
        {PROGRESS.map((label, i) => {
          const state = done ? "done" : i === 0 ? "active" : "waiting";
          return (
            <li
              key={label}
              className={cx("flex items-center gap-3", state === "waiting" && "text-text-muted")}
            >
              {state === "done" ? <Check aria-hidden="true" size={20} className="text-ok" /> : null}
              {state === "active" ? (
                <Loader2 aria-hidden="true" size={20} className="animate-spin" />
              ) : null}
              {state === "waiting" ? <Circle aria-hidden="true" size={20} /> : null}
              <span>{label}</span>
              <span className="sr-only">
                {state === "done" ? "(done)" : state === "active" ? "(in progress)" : "(waiting)"}
              </span>
            </li>
          );
        })}
      </ol>
    </section>
  );
}

function ConnectTelegram() {
  const navigate = useNavigate();
  const client = useQueryClient();
  const [expired, setExpired] = useState(false);
  const deepLink = useQuery({
    queryKey: ["telegram-link"],
    queryFn: () => unwrap(api.POST("/api/v1/telegram/link")),
    staleTime: Infinity,
    gcTime: 0,
  });
  const me = useMe();
  const connected = me.data?.telegram != null;

  // Poll /me every 3 s until the bot reports the chat linked (UI-UX §4.3).
  useEffect(() => {
    if (connected) return;
    const timer = setInterval(() => {
      void client.invalidateQueries({ queryKey: ME_KEY });
    }, TELEGRAM_POLL_MS);
    return () => {
      clearInterval(timer);
    };
  }, [connected, client]);

  useEffect(() => {
    if (!deepLink.data) return;
    const timer = setTimeout(() => {
      setExpired(true);
    }, deepLink.data.expires_in_s * 1000);
    return () => {
      clearTimeout(timer);
    };
  }, [deepLink.data]);

  const toDashboard = () => {
    void navigate("/dashboard");
  };
  return (
    <section aria-labelledby="tg" className="flex flex-col gap-4">
      <h1 id="tg" className="text-h1">
        Connect Telegram
      </h1>
      {connected ? (
        <>
          <Banner tone="info">Connected. Your answers will come to Telegram too.</Banner>
          <Button onClick={toDashboard}>Go to your dashboard</Button>
        </>
      ) : (
        <>
          <p className="text-body">Get your attendance and safe skips in Telegram.</p>
          {deepLink.isError ? (
            <Banner tone="error">Something went wrong. Please try again.</Banner>
          ) : null}
          {deepLink.data && !expired ? (
            <>
              <a
                href={deepLink.data.deep_link}
                target="_blank"
                rel="noopener noreferrer"
                className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-input bg-primary px-4 font-semibold text-on-primary md:w-auto"
              >
                <Send aria-hidden="true" size={20} />
                Open Telegram
              </a>
              <div className="hidden md:block">
                <QRCodeSVG
                  value={deepLink.data.deep_link}
                  size={176}
                  title="QR code to open the bot in Telegram"
                  className="rounded-input border border-border bg-white p-2"
                />
              </div>
              <p className="text-small text-text-muted">
                This link works once and expires in 10 minutes.
              </p>
              <p role="status" className="inline-flex items-center gap-2 text-small">
                <Loader2 aria-hidden="true" size={16} className="animate-spin" />
                Waiting for Telegram…
              </p>
            </>
          ) : null}
          {expired ? (
            <Button
              variant="secondary"
              onClick={() => {
                setExpired(false);
                void deepLink.refetch();
              }}
            >
              Get a new link
            </Button>
          ) : null}
          <Button variant="ghost" onClick={toDashboard}>
            Skip for now
          </Button>
        </>
      )}
    </section>
  );
}

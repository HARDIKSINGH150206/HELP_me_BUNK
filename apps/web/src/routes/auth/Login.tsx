import { useState } from "react";
import { Link, useLocation, useNavigate, useSearchParams } from "react-router";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";
import { Banner, Button, ErrorSummary } from "@/components";
import { AuthPage } from "@/features/auth/AuthPage";
import { Field } from "@/features/auth/Field";
import { homeFor, useResetSession } from "@/features/auth/session";
import { useAuthForm } from "@/features/auth/useForm";

/** Only same-site paths, so `?next=` can't send anyone to another site. */
export function safeNext(next: string | null): string | null {
  return next !== null && next.startsWith("/") && !next.startsWith("//") ? next : null;
}

/** UI-UX §4.2: Username, Password → Log in → where they were going, or home (§3). */
export function Login() {
  const form = useAuthForm(["username", "password"], false);
  const resetSession = useResetSession();
  const navigate = useNavigate();
  const [params] = useSearchParams();
  const notice = (useLocation().state as { notice?: string } | null)?.notice;
  const [done, setDone] = useState(false);

  const submit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (Object.keys(form.validate()).length > 0) return;
    form.setSubmitting(true);
    try {
      await unwrap(
        api.POST("/api/v1/auth/login", {
          body: { username: form.values.username ?? "", password: form.values.password ?? "" },
        }),
      );
      setDone(true);
      await resetSession();
      await navigate(safeNext(params.get("next")) ?? (await homeFor()), { replace: true });
    } catch (err) {
      setDone(false);
      form.fail(err);
    } finally {
      form.setSubmitting(false);
    }
  };

  return (
    <AuthPage title="Log in">
      {notice ? <Banner tone="info">{notice}</Banner> : null}
      <form noValidate onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
        <ErrorSummary errors={form.summary} message={form.formError} focusKey={form.attempts} />
        <Field form={form} name="username" label="Username" autoComplete="username" />
        <Field
          form={form}
          name="password"
          label="Password"
          type="password"
          autoComplete="current-password"
        />
        <Button type="submit" loading={form.submitting || done}>
          Log in
        </Button>
      </form>
      <div className="flex flex-col gap-2 text-small">
        <Link to="/forgot" className="text-primary underline">Forgot password?</Link>
        <p>
          New here? <Link to="/register" className="text-primary underline">Create an account</Link>
        </p>
      </div>
    </AuthPage>
  );
}

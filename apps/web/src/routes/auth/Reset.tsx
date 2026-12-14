import { Link, useNavigate, useSearchParams } from "react-router";

import { api } from "@/api/client";
import { ApiError, unwrap } from "@/api/errors";
import { Banner, Button, ErrorSummary } from "@/components";
import { AuthPage } from "@/features/auth/AuthPage";
import { Field } from "@/features/auth/Field";
import { useResetSession } from "@/features/auth/session";
import { useAuthForm } from "@/features/auth/useForm";

export const CHANGED = "Password changed. Log in with your new password.";
const INVALID = "This reset link is invalid or has expired.";

/** UI-UX §4.2: New password, Confirm → Set password (`/reset?token=`). */
export function Reset() {
  const form = useAuthForm(["password", "password_confirm"], true);
  const resetSession = useResetSession();
  const navigate = useNavigate();
  const token = useSearchParams()[0].get("token") ?? "";

  const submit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (Object.keys(form.validate()).length > 0) return;
    form.setSubmitting(true);
    try {
      await unwrap(
        api.POST("/api/v1/auth/password-reset/confirm", {
          body: {
            token,
            password: form.values.password ?? "",
            password_confirm: form.values.password_confirm ?? "",
          },
        }),
      );
      await resetSession(); // the API ended every session (AUTH-10)
      await navigate("/login", { replace: true, state: { notice: CHANGED } });
    } catch (err) {
      form.fail(err instanceof ApiError && err.code === "RESET_TOKEN_INVALID" ? new ApiError(err.status, err.code, INVALID) : err);
    } finally {
      form.setSubmitting(false);
    }
  };

  if (token === "") {
    return (
      <AuthPage title="Set a new password">
        <Banner tone="error">{INVALID}</Banner>
        <Link to="/forgot" className="text-small text-primary underline">Get a new link</Link>
      </AuthPage>
    );
  }
  return (
    <AuthPage title="Set a new password">
      <form noValidate onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
        <ErrorSummary errors={form.summary} message={form.formError} focusKey={form.attempts} />
        <Field
          form={form}
          name="password"
          label="New password"
          type="password"
          autoComplete="new-password"
          helper="At least 8 characters."
        />
        <Field
          form={form}
          name="password_confirm"
          label="Confirm password"
          type="password"
          autoComplete="new-password"
        />
        <Button type="submit" loading={form.submitting}>
          Set password
        </Button>
      </form>
      {form.formError === INVALID ? (
        <Link to="/forgot" className="text-small text-primary underline">Get a new link</Link>
      ) : null}
    </AuthPage>
  );
}

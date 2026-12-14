import { useState } from "react";
import { Link } from "react-router";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";
import { Banner, Button, ErrorSummary } from "@/components";
import { AuthPage } from "@/features/auth/AuthPage";
import { Field } from "@/features/auth/Field";
import { useAuthForm } from "@/features/auth/useForm";

export const SENT = "If that email exists, we've sent a link.";

/** UI-UX §4.2: Email → Send reset link. Always the same answer (AUTH-05). */
export function Forgot() {
  const form = useAuthForm(["email"], false);
  const [sent, setSent] = useState(false);

  const submit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (Object.keys(form.validate()).length > 0) return;
    form.setSubmitting(true);
    try {
      await unwrap(
        api.POST("/api/v1/auth/password-reset/request", {
          body: { email: form.values.email ?? "" },
        }),
      );
      setSent(true);
    } catch (err) {
      form.fail(err);
    } finally {
      form.setSubmitting(false);
    }
  };

  return (
    <AuthPage title="Reset your password">
      {sent ? (
        <Banner tone="info">{SENT}</Banner>
      ) : (
        <form noValidate onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
          <ErrorSummary errors={form.summary} message={form.formError} focusKey={form.attempts} />
          <Field form={form} name="email" label="Email" type="email" autoComplete="email" />
          <Button type="submit" loading={form.submitting}>
            Send reset link
          </Button>
        </form>
      )}
      <Link to="/login" className="text-small text-primary underline">Back to log in</Link>
    </AuthPage>
  );
}

import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";
import { Button, ErrorSummary } from "@/components";
import { AuthPage } from "@/features/auth/AuthPage";
import { Field } from "@/features/auth/Field";
import { useResetSession } from "@/features/auth/session";
import { useAuthForm } from "@/features/auth/useForm";

const FIELDS = ["username", "email", "password", "password_confirm"] as const;

/** UI-UX §4.2: Username, Email, Password, Confirm → Create account → onboarding. */
export function Register() {
  const form = useAuthForm([...FIELDS], true);
  const resetSession = useResetSession();
  const navigate = useNavigate();
  const [done, setDone] = useState(false);

  const submit = async (e: React.SyntheticEvent) => {
    e.preventDefault();
    if (Object.keys(form.validate()).length > 0) return;
    form.setSubmitting(true);
    try {
      await unwrap(
        api.POST("/api/v1/auth/register", {
          body: {
            username: form.values.username ?? "",
            email: form.values.email ?? "",
            password: form.values.password ?? "",
            password_confirm: form.values.password_confirm ?? "",
          },
        }),
      );
      setDone(true);
      await resetSession();
      await navigate("/onboarding");
    } catch (err) {
      form.fail(err);
    } finally {
      form.setSubmitting(false);
    }
  };

  return (
    <AuthPage title="Create account">
      <form noValidate onSubmit={(e) => void submit(e)} className="flex flex-col gap-4">
        <ErrorSummary errors={form.summary} message={form.formError} focusKey={form.attempts} />
        <Field
          form={form}
          name="username"
          label="Username"
          autoComplete="username"
          helper="3–32 letters, numbers or underscores."
        />
        <Field form={form} name="email" label="Email" type="email" autoComplete="email" />
        <Field
          form={form}
          name="password"
          label="Password"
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
        <Button type="submit" loading={form.submitting || done}>
          Create account
        </Button>
      </form>
      <p className="text-small">
        Already have an account? <Link to="/login" className="text-primary underline">Log in</Link>
      </p>
    </AuthPage>
  );
}

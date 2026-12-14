import { useCallback, useState } from "react";

import { ApiError } from "@/api/errors";

import { check, type Errors, type Field, serverMessage, type Values } from "./validation";

/** Field values, errors shown on blur and on submit (UI-UX §4.2, §9), the API's
    field errors, and one form-level error for everything else. */
export function useAuthForm(fields: Field[], strict: boolean) {
  const [values, setValues] = useState<Values>({});
  const [errors, setErrors] = useState<Errors>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [attempts, setAttempts] = useState(0); // moves focus to the error summary (UI-UX §10)

  const set = useCallback((field: Field, value: string) => {
    setValues((v) => ({ ...v, [field]: value }));
  }, []);

  const blur = useCallback(
    (field: Field) => {
      setErrors((e) => ({ ...e, [field]: check(field, values, strict) }));
    },
    [values, strict],
  );

  /** Validates every field; returns the errors (empty if all fine). */
  const validate = useCallback((): Errors => {
    const found: Errors = {};
    for (const f of fields) {
      const message = check(f, values, strict);
      if (message) found[f] = message;
    }
    setErrors(found);
    setFormError(null);
    setAttempts((n) => n + 1);
    return found;
  }, [fields, values, strict]);

  /** Shows an API error on its fields, or as the form-level message. */
  const fail = useCallback(
    (err: unknown) => {
      setAttempts((n) => n + 1);
      if (err instanceof ApiError) {
        const mapped: Errors = {};
        for (const [field, reason] of Object.entries(err.fields)) {
          if ((fields as string[]).includes(field)) {
            mapped[field as Field] = serverMessage(field, reason);
          }
        }
        if (Object.keys(mapped).length > 0) {
          setErrors(mapped);
          return;
        }
        setFormError(err.message);
        return;
      }
      setFormError("Something went wrong. Please try again.");
    },
    [fields],
  );

  /** `[input id, message]` pairs for the error summary, in field order; empty until
      the first submit, so blur errors show only under their fields. */
  const summary: [string, string][] = attempts === 0 ? [] : fields.flatMap((f) => {
    const message = errors[f];
    return message ? [[f, message] as [string, string]] : [];
  });

  return {
    values,
    errors,
    formError,
    submitting,
    attempts,
    summary,
    setSubmitting,
    set,
    blur,
    validate,
    fail,
  };
}

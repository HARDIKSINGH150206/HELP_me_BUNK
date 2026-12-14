import { PasswordField, TextField } from "@/components";

import type { useAuthForm } from "./useForm";
import type { Field as FieldName } from "./validation";

type Form = ReturnType<typeof useAuthForm>;

/** A TextField wired to the auth form: value, change, blur validation and its error. */
export function Field({
  form,
  name,
  label,
  type = "text",
  autoComplete,
  helper,
}: {
  form: Form;
  name: FieldName;
  label: string;
  type?: "text" | "email" | "password";
  autoComplete: string;
  helper?: string;
}) {
  const props = {
    id: name,
    name,
    label,
    helper,
    autoComplete,
    error: form.errors[name],
    value: form.values[name] ?? "",
    onChange: (e: React.ChangeEvent<HTMLInputElement>) => {
      form.set(name, e.currentTarget.value);
    },
    onBlur: () => {
      form.blur(name);
    },
  };
  return type === "password" ? (
    <PasswordField {...props} />
  ) : (
    <TextField {...props} type={type} />
  );
}

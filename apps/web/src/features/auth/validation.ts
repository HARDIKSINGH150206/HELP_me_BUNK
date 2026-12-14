// Auth form rules and messages (UI-UX §9). The client checks what it can on blur
// and submit; the API checks again and its field reasons map to the same words.

export type Field = "username" | "email" | "password" | "password_confirm";
export type Values = Partial<Record<Field, string>>;
export type Errors = Partial<Record<Field, string>>;

export const MESSAGES = {
  usernameTaken: "That username is taken.",
  emailTaken: "That email is already registered.",
  usernameFormat: "Use 3–32 letters, numbers or underscores.",
  emailFormat: "Enter a valid email address.",
  passwordShort: "Use at least 8 characters.",
  passwordLong: "Use at most 128 characters.",
  passwordBreached: "This password appears in known data breaches. Choose another.",
  passwordIsUsername: "Your password can't be your username.",
  passwordsDiffer: "Passwords don't match.",
  required: "This field is required.",
} as const;

const USERNAME = /^[A-Za-z0-9_]{3,32}$/;
const EMAIL = /^[^@\s]+@[^@\s]+\.[^@\s]+$/;

/** One field's client-side error, or undefined. `strict` adds the register rules. */
export function check(field: Field, values: Values, strict: boolean): string | undefined {
  const v = values[field] ?? "";
  if (v === "") return MESSAGES.required;
  switch (field) {
    case "username":
      return strict && !USERNAME.test(v) ? MESSAGES.usernameFormat : undefined;
    case "email":
      return EMAIL.test(v) && v.length <= 254 ? undefined : MESSAGES.emailFormat;
    case "password":
      if (!strict) return undefined;
      if (v.length < 8) return MESSAGES.passwordShort;
      if (v.length > 128) return MESSAGES.passwordLong;
      if (v.toLowerCase() === values.username?.toLowerCase()) {
        return MESSAGES.passwordIsUsername;
      }
      return undefined;
    case "password_confirm":
      return v === values.password ? undefined : MESSAGES.passwordsDiffer;
  }
}

/** UI-UX §9 words for an API field reason (VALIDATION_ERROR or *_TAKEN). */
export function serverMessage(field: string, reason: string): string {
  if (reason === "taken") return field === "email" ? MESSAGES.emailTaken : MESSAGES.usernameTaken;
  if (reason === "breached") return MESSAGES.passwordBreached;
  if (reason === "same_as_username") return MESSAGES.passwordIsUsername;
  if (reason === "mismatch") return MESSAGES.passwordsDiffer;
  if (field === "email") return MESSAGES.emailFormat;
  if (field === "username") return MESSAGES.usernameFormat;
  if (field === "password") {
    return reason === "string_too_long" ? MESSAGES.passwordLong : MESSAGES.passwordShort;
  }
  return MESSAGES.required;
}

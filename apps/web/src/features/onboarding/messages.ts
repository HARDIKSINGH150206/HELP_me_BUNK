// Words for a failed link job (UI-UX §4.3, §8, §9).

export const ERP_DOWN = "The college ERP isn't responding. Try again in a few minutes.";
export const WRONG_ERP = "Wrong ERP username or password.";
export const TOO_LONG = "That took too long. Please try again in a few minutes.";

const BY_CODE: Record<string, string> = {
  ERP_AUTH_INVALID: WRONG_ERP,
  ERP_UNAVAILABLE: ERP_DOWN,
  ERP_RATE_LIMITED: ERP_DOWN,
  CIRCUIT_OPEN: ERP_DOWN,
  ERP_ACCOUNT_IN_USE: "This ERP account is already linked to another account.",
  ERP_SCHEMA_CHANGED:
    "We couldn't read the ERP's data this time. Your saved data is unchanged, and we've been alerted.",
  ERP_DATA_INVALID:
    "We couldn't read the ERP's data this time. Your saved data is unchanged, and we've been alerted.",
  ERP_FORBIDDEN: "The ERP refused access. We've been alerted.",
  JOB_TIMEOUT: TOO_LONG,
};

export function linkFailure(code: string | null): string {
  return BY_CODE[code ?? ""] ?? "Something went wrong. Please try again.";
}

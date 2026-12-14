// The API's error shape (SRS §4): { error: { code, message, fields? } }.

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly fields: Record<string, string> = {},
  ) {
    super(message);
    this.name = "ApiError";
  }
}

interface ErrorBody {
  error?: { code?: unknown; message?: unknown; fields?: unknown };
}

/** The typed result of an openapi-fetch call, or an ApiError. A failed fetch (no
    network) becomes code NETWORK_ERROR. */
export async function unwrap<T>(
  call: Promise<{ data?: T; error?: unknown; response: Response }>,
): Promise<T> {
  let result;
  try {
    result = await call;
  } catch {
    throw new ApiError(0, "NETWORK_ERROR", "Something went wrong. Please try again.");
  }
  const { data, error, response } = result;
  if (response.ok) return data as T;
  const body = (error ?? {}) as ErrorBody;
  const e = body.error ?? {};
  throw new ApiError(
    response.status,
    typeof e.code === "string" ? e.code : "INTERNAL_ERROR",
    typeof e.message === "string" ? e.message : "Something went wrong. Please try again.",
    e.fields !== null && typeof e.fields === "object" ? (e.fields as Record<string, string>) : {},
  );
}

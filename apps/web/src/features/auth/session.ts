import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback } from "react";

import { api } from "@/api/client";
import { ApiError, unwrap } from "@/api/errors";

export const ME_KEY = ["me"] as const;
export const ERP_LINK_KEY = ["erp-link"] as const;

/** The signed-in student, or null when there is no session (401). */
export function useMe() {
  return useQuery({
    queryKey: ME_KEY,
    queryFn: async () => {
      try {
        return await unwrap(api.GET("/api/v1/me"));
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) return null;
        throw err;
      }
    },
    staleTime: 60_000,
  });
}

/** Where a signed-in student goes: onboarding until the ERP is linked (UI-UX §3). */
export async function homeFor(): Promise<string> {
  const link = await unwrap(api.GET("/api/v1/erp/link"));
  return link.linked ? "/dashboard" : "/onboarding";
}

/** Clears cached account data after login, logout or a password reset. */
export function useResetSession() {
  const client = useQueryClient();
  return useCallback(async () => {
    client.removeQueries();
    await client.invalidateQueries({ queryKey: ME_KEY });
  }, [client]);
}

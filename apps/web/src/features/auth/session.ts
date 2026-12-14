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

/** After login or register: drop every cached answer and refetch the ones on screen, so
    the always-mounted layout sees the new session too (`removeQueries` left it holding a
    deleted query: no navigation until a reload, found by the P8-04 journey test). */
export function useSignedIn() {
  const client = useQueryClient();
  return useCallback(async () => {
    await client.resetQueries();
  }, [client]);
}

/** After logout, account deletion or a password reset: mark the session signed out at
    once (no refetch that could redirect mid-navigation), and drop the rest. */
export function useSignedOut() {
  const client = useQueryClient();
  return useCallback(() => {
    client.setQueryData(ME_KEY, null);
    client.removeQueries({ predicate: (q) => q.queryKey[0] !== ME_KEY[0] });
    return Promise.resolve();
  }, [client]);
}

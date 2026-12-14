// Read queries for the dashboard and subject detail (SRS ATT-01, ATT-02, ATT-05).
import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";
import { ERP_LINK_KEY } from "@/features/auth/session";

export const KEYS = {
  attendance: ["attendance"] as const,
  today: ["calendar", "today"] as const,
  semester: ["attendance", "semester"] as const,
  history: ["attendance", "history"] as const,
  calendar: (from: string, to: string) => ["calendar", from, to] as const,
};

export function useAttendance() {
  return useQuery({
    queryKey: KEYS.attendance,
    queryFn: () => unwrap(api.GET("/api/v1/attendance")),
  });
}

export function useToday() {
  return useQuery({
    queryKey: KEYS.today,
    queryFn: () => unwrap(api.GET("/api/v1/calendar/today")),
  });
}

export function useSemester() {
  return useQuery({
    queryKey: KEYS.semester,
    queryFn: () => unwrap(api.GET("/api/v1/attendance/semester")),
  });
}

export function useHistory() {
  return useQuery({
    queryKey: KEYS.history,
    queryFn: () => unwrap(api.GET("/api/v1/attendance/history")),
  });
}

export function useCalendar(from: string, to: string) {
  return useQuery({
    queryKey: KEYS.calendar(from, to),
    queryFn: () =>
      unwrap(api.GET("/api/v1/calendar", { params: { query: { from, to } } })),
  });
}

export function useErpLink() {
  return useQuery({
    queryKey: ERP_LINK_KEY,
    queryFn: () => unwrap(api.GET("/api/v1/erp/link")),
  });
}

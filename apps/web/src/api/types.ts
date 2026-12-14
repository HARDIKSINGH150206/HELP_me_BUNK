// Display types from the generated API schema (make types). Components take these
// as they are: the API computes every number (CLAUDE.md hard rule 3).
import type { components } from "./schema";

type S = components["schemas"];
export type Status = S["SubjectOut"]["status"];
export type Subject = S["SubjectOut"];
export type Attendance = S["AttendanceOut"];
export type Today = S["TodayOut"];
export type TodayBlock = S["TodayBlockOut"];
export type Simulated = S["SimulatedOut"];
export type SimulateResult = S["SimulateOut"];
export type SubjectRef = S["SubjectRefOut"];

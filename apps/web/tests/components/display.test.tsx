import { cleanup, render, screen, within } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router";
import { afterEach, describe, expect, it } from "vitest";

import {
  FreshnessBar,
  ProgressBar,
  ResultsTable,
  Sparkline,
  StatusChip,
  StepIndicator,
  SubjectCard,
  TodayStrip,
  toRecover,
} from "@/components";

import { RESULT, SUBJECT, TODAY } from "./fixtures";

afterEach(cleanup);

function inRouter(ui: React.ReactNode) {
  const router = createMemoryRouter([{ path: "*", element: ui }]);
  return render(<RouterProvider router={router} />);
}

describe("StatusChip (UI-UX §7, §10)", () => {
  it.each([
    ["OK", "OK"],
    ["EDGE", "EDGE"],
    ["BELOW", "BELOW"],
    ["NO_CLASSES", "NO CLASSES"],
  ] as const)("%s has a text label, not only a colour", (status, label) => {
    render(<StatusChip status={status} />);
    expect(screen.getByText(label)).toBeTruthy();
  });
});

describe("ProgressBar (UI-UX §7)", () => {
  it("is a meter with the API's value and the target", () => {
    render(<ProgressBar tenths={743} label="74.3%" target={75} tone="below" />);
    const meter = screen.getByRole("meter");
    expect(meter.getAttribute("aria-valuenow")).toBe("74.3");
    expect(meter.getAttribute("aria-valuetext")).toBe("74.3%, target 75%");
    expect(screen.getByTestId("target-marker").style.left).toBe("75%");
  });
});

describe("SubjectCard (UI-UX §4.4)", () => {
  it("shows the API's numbers and links to the subject", () => {
    inRouter(<SubjectCard subject={SUBJECT} target={75} />);
    const link = screen.getByRole("link");
    expect(link.getAttribute("href")).toBe(`/subjects/${SUBJECT.subject_id}`);
    expect(within(link).getByText("74.3%")).toBeTruthy();
    expect(within(link).getByText("26 of 35")).toBeTruthy();
    expect(within(link).getByText("Attend 1 more to get back to 75%")).toBeTruthy();
  });

  it.each([
    [{ status: "OK", can_skip_now: 3 }, "Can skip 3"],
    [{ status: "EDGE" }, "No skips left"],
    [{ status: "NO_CLASSES", percent_tenths: null }, "No classes yet"],
  ] as const)("action line for %o", (overrides, text) => {
    inRouter(<SubjectCard subject={{ ...SUBJECT, ...overrides }} target={75} />);
    expect(screen.getByText(text)).toBeTruthy();
  });
});

describe("FreshnessBar (UI-UX §4.4)", () => {
  it.each([
    [{ kind: "normal", updatedAt: "10:30 AM" }, "Updated 10:30 AM"],
    [{ kind: "syncing" }, "Syncing…"],
    [{ kind: "stale", hours: 7 }, "Data is 7 hours old"],
    [{ kind: "erp_down" }, "The college ERP isn't responding. Showing your last saved data."],
    [{ kind: "session_expired" }, "Enter your ERP password to refresh"],
  ] as const)("%o", (state, text) => {
    render(<FreshnessBar state={state} />);
    expect(screen.getByRole("status").textContent).toContain(text);
  });
});

describe("TodayStrip (UI-UX §4.4)", () => {
  it("lists classes in order with their marks and can be scrolled by keyboard", () => {
    render(<TodayStrip today={TODAY} />);
    const region = screen.getByRole("region", { name: "Today's classes" });
    expect(region.tabIndex).toBe(0);
    const items = within(region).getAllByRole("listitem").map((li) => li.textContent);
    expect(items).toEqual([
      "09:00Operating SystemsAttend",
      "11:00Database SystemsSafe to skip",
    ]);
  });

  it("shows a holiday or no classes", () => {
    render(<TodayStrip today={{ ...TODAY, holiday: "Gandhi Jayanti", classes: [] }} />);
    expect(screen.getByText("Holiday: Gandhi Jayanti")).toBeTruthy();
    cleanup();
    render(<TodayStrip today={{ ...TODAY, classes: [] }} />);
    expect(screen.getByText("No classes today")).toBeTruthy();
  });
});

describe("ResultsTable (UI-UX §4.6)", () => {
  it("shows the API's values in the table and the stacked cards", () => {
    render(<ResultsTable results={[RESULT]} />);
    const row = screen.getByRole("row", { name: /Operating Systems/ });
    expect(row.textContent).toContain("74.3%");
    expect(row.textContent).toContain("70.3%");
    expect(row.textContent).toContain("Attend 7");
    expect(screen.getByRole("list", { name: "Plan results" })).toBeTruthy();
  });

  it("says in words when recovery isn't possible", () => {
    expect(toRecover({ ...RESULT, recovery_possible: false })).toBe(
      "Not possible before semester end",
    );
    expect(toRecover({ ...RESULT, status_after: "OK" })).toBe("-");
  });
});

describe("Sparkline (UI-UX §4.5)", () => {
  it("draws an SVG with the target line, breaking at missing days", () => {
    const { container } = render(
      <Sparkline points={[780, 770, null, 760, 743]} target={75} label="History" />,
    );
    expect(screen.getByRole("img", { name: "History" })).toBeTruthy();
    expect(container.querySelectorAll("polyline")).toHaveLength(2);
    expect(container.querySelector("line")?.getAttribute("stroke-dasharray")).toBe("4 4");
  });
});

describe("StepIndicator (UI-UX §4.3)", () => {
  it("says which step this is", () => {
    render(<StepIndicator steps={["How it works", "Link ERP", "Telegram"]} current={1} />);
    expect(screen.getByText("Step 2 of 3")).toBeTruthy();
    expect(screen.getByText("Link ERP").getAttribute("aria-current")).toBe("step");
  });
});

describe("Sparkline scale (P7-08)", () => {
  it("spans the data and the target, so small changes show", () => {
    const { container } = render(
      <Sparkline points={[780, 743]} target={75} label="History" height={48} />,
    );
    const ys = (container.querySelector("polyline")?.getAttribute("points") ?? "")
      .split(" ")
      .map((p) => Number(p.split(",")[1]));
    expect(Math.abs((ys[0] ?? 0) - (ys[1] ?? 0))).toBeGreaterThan(10); // was about 2 px on 0–100%
  });
});

describe("percentLabel (BR-03: the API sends the number without a sign)", () => {
  it("adds % and shows - for no classes", async () => {
    const { percentLabel } = await import("@/lib/format");
    expect(percentLabel("74.3")).toBe("74.3%");
    expect(percentLabel("100.0")).toBe("100.0%");
    expect(percentLabel("—")).toBe("-");
  });
});

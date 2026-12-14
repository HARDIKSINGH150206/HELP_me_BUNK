import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Button, Checkbox, DateRangePicker, PasswordField, Stepper, TextField } from "@/components";

afterEach(cleanup);

describe("Button (UI-UX §7)", () => {
  it("is at least 44 px and blocks clicks while loading", () => {
    const onClick = vi.fn();
    render(
      <Button loading onClick={onClick}>
        Save
      </Button>,
    );
    const button = screen.getByRole("button", { name: "Save" });
    expect(button.className).toContain("min-h-11");
    expect(button.getAttribute("aria-busy")).toBe("true");
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(button);
    expect(onClick).not.toHaveBeenCalled();
  });

  it("defaults to type=button so it never submits a form by accident", () => {
    render(<Button>Go</Button>);
    expect(screen.getByRole("button").getAttribute("type")).toBe("button");
  });
});

describe("TextField (UI-UX §7, §10)", () => {
  it("ties the label, helper and error to the input", () => {
    render(<TextField label="Username" helper="3–32 characters" error="Taken" />);
    const input = screen.getByLabelText("Username");
    const ids = (input.getAttribute("aria-describedby") ?? "").split(" ");
    const texts = ids.map((id) => document.getElementById(id)?.textContent);
    expect(texts).toEqual(["Taken", "3–32 characters"]);
    expect(input.getAttribute("aria-invalid")).toBe("true");
  });

  it("has no error state when valid", () => {
    render(<TextField label="Email" />);
    const input = screen.getByLabelText("Email");
    expect(input.hasAttribute("aria-invalid")).toBe(false);
    expect(input.hasAttribute("aria-describedby")).toBe(false);
  });
});

describe("PasswordField (UI-UX §4.3)", () => {
  it("shows and hides the password", () => {
    render(<PasswordField label="ERP password" />);
    const input = screen.getByLabelText("ERP password");
    expect(input.getAttribute("type")).toBe("password");
    fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(input.getAttribute("type")).toBe("text");
    fireEvent.click(screen.getByRole("button", { name: "Hide password" }));
    expect(input.getAttribute("type")).toBe("password");
  });
});

describe("Checkbox (UI-UX §7)", () => {
  it("toggles from its label text", () => {
    render(<Checkbox label="I agree" />);
    const box = screen.getByRole("checkbox", { name: "I agree" });
    fireEvent.click(screen.getByText("I agree"));
    expect((box as HTMLInputElement).checked).toBe(true);
  });
});

describe("Stepper (UI-UX §7)", () => {
  it("steps and clamps to its range", () => {
    const onChange = vi.fn();
    const { rerender } = render(
      <Stepper label="Skip next" value={1} min={1} max={3} onChange={onChange} />,
    );
    const dec = screen.getByRole("button", { name: "Decrease Skip next" });
    expect((dec as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Increase Skip next" }));
    expect(onChange).toHaveBeenLastCalledWith(2);
    fireEvent.change(screen.getByLabelText("Skip next"), { target: { value: "99" } });
    expect(onChange).toHaveBeenLastCalledWith(3);
    rerender(<Stepper label="Skip next" value={3} min={1} max={3} onChange={onChange} />);
    const inc = screen.getByRole<HTMLButtonElement>("button", { name: "Increase Skip next" });
    expect(inc.disabled).toBe(true);
  });
});

describe("DateRangePicker (UI-UX §7)", () => {
  it("limits the dates to the semester and the end to after the start", () => {
    render(
      <DateRangePicker
        value={{ from: "2026-10-10", to: "" }}
        onChange={() => undefined}
        min="2026-08-01"
        max="2026-12-15"
      />,
    );
    const from = screen.getByLabelText("From");
    const to = screen.getByLabelText("To");
    expect(from.getAttribute("min")).toBe("2026-08-01");
    expect(to.getAttribute("min")).toBe("2026-10-10");
    expect(to.getAttribute("max")).toBe("2026-12-15");
  });
});

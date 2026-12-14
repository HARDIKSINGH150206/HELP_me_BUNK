import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { useState } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { Banner, Dialog, ToastProvider, useToast } from "@/components";
import { TOAST_MS } from "@/components/Toast";
import { applyTheme, storedTheme, THEME_KEY } from "@/lib/theme";

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  localStorage.clear();
  document.documentElement.removeAttribute("data-theme");
});

function DialogHost() {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        type="button"
        onClick={() => {
          setOpen(true);
        }}
      >
        Open
      </button>
      <Dialog
        open={open}
        title="Disconnect?"
        onClose={() => {
          setOpen(false);
        }}
      >
        <button type="button">Yes</button>
      </Dialog>
    </>
  );
}

describe("Dialog (UI-UX §7)", () => {
  it("moves focus in, traps Tab, closes on Esc and returns focus", () => {
    render(<DialogHost />);
    const opener = screen.getByRole("button", { name: "Open" });
    opener.focus();
    fireEvent.click(opener);
    const dialog = screen.getByRole("dialog", { name: "Disconnect?" });
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    const close = screen.getByRole("button", { name: "Close" });
    const yes = screen.getByRole("button", { name: "Yes" });
    expect(document.activeElement).toBe(close);
    yes.focus();
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(close);
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(yes);
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(opener);
  });
});

function ToastButton() {
  const toast = useToast();
  return (
    <button
      type="button"
      onClick={() => {
        toast("Saved");
      }}
    >
      Save
    </button>
  );
}

describe("Toast (UI-UX §7, §10)", () => {
  it("announces in a status region and goes away", () => {
    vi.useFakeTimers();
    render(
      <ToastProvider>
        <ToastButton />
      </ToastProvider>,
    );
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByRole("status").textContent).toContain("Saved");
    act(() => {
      vi.advanceTimersByTime(TOAST_MS);
    });
    expect(screen.getByRole("status").textContent).not.toContain("Saved");
  });

  it("needs a provider", () => {
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    expect(() => render(<ToastButton />)).toThrow("ToastProvider");
  });
});

describe("Banner (UI-UX §7)", () => {
  it("announces errors as alerts and others as status", () => {
    render(<Banner tone="error">Down</Banner>);
    expect(screen.getByRole("alert").textContent).toBe("Down");
    cleanup();
    render(<Banner tone="warning">Old</Banner>);
    expect(screen.getByRole("status").textContent).toBe("Old");
  });
});

describe("theme (UI-UX §11.2)", () => {
  it("follows the system unless one is chosen", () => {
    expect(storedTheme()).toBe("system");
    localStorage.setItem(THEME_KEY, "dark");
    expect(storedTheme()).toBe("dark");
    localStorage.setItem(THEME_KEY, "purple");
    expect(storedTheme()).toBe("system");
    applyTheme("dark");
    expect(document.documentElement.getAttribute("data-theme")).toBe("dark");
    applyTheme("system");
    expect(document.documentElement.hasAttribute("data-theme")).toBe(false);
  });
});

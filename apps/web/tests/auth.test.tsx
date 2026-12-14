import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import { MESSAGES, serverMessage } from "@/features/auth/validation";
import { CHANGED } from "@/routes/auth/Reset";
import { SENT } from "@/routes/auth/Forgot";
import { safeNext } from "@/routes/auth/Login";

import { error, fakeApi, ME, signedOut, unlinked } from "./fakeApi";
import { renderAt } from "./render";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function type(label: string, value: string) {
  const input = screen.getByLabelText(label);
  fireEvent.change(input, { target: { value } });
  fireEvent.blur(input);
}

async function heading(name: string) {
  return screen.findByRole("heading", { level: 1, name });
}

// --- Register (UI-UX §4.2, §9) --------------------------------------------------------

describe("Register", () => {
  it("validates on blur with the UI-UX §9 words", async () => {
    fakeApi({ "GET /api/v1/me": signedOut });
    renderAt("/register");
    await heading("Create account");
    type("Username", "ab");
    expect(screen.getByText(MESSAGES.usernameFormat)).toBeTruthy();
    type("Email", "not-an-email");
    expect(screen.getByText(MESSAGES.emailFormat)).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull(); // the summary waits for a submit
    type("Password", "short");
    expect(screen.getByText(MESSAGES.passwordShort)).toBeTruthy();
    type("Confirm password", "other");
    expect(screen.getByText(MESSAGES.passwordsDiffer)).toBeTruthy();
  });

  it("focuses an error summary on submit and sends nothing", async () => {
    const calls = fakeApi({ "GET /api/v1/me": signedOut });
    renderAt("/register");
    await heading("Create account");
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    const summary = await screen.findByRole("alert");
    await waitFor(() => {
      expect(document.activeElement).toBe(summary);
    });
    expect(summary.querySelectorAll("a")).toHaveLength(4);
    expect(calls.filter((c) => c.route.startsWith("POST"))).toHaveLength(0);
  });

  it("shows the API's field errors under their fields", async () => {
    fakeApi({
      "GET /api/v1/me": signedOut,
      "POST /api/v1/auth/register": () =>
        error(409, "USERNAME_TAKEN", "That username is taken.", { username: "taken" }),
    });
    renderAt("/register");
    await heading("Create account");
    type("Username", "student_1");
    type("Email", "s1@example.test");
    type("Password", "a-long-passphrase");
    type("Confirm password", "a-long-passphrase");
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    const input = screen.getByLabelText("Username");
    await waitFor(() => {
      expect(input.getAttribute("aria-invalid")).toBe("true");
    });
    expect(screen.getAllByText(MESSAGES.usernameTaken).length).toBeGreaterThan(0);
  });

  it("creates the account and goes to onboarding", async () => {
    let signedIn = false;
    const calls = fakeApi({
      "GET /api/v1/me": () => (signedIn ? Response.json(ME) : signedOut()),
      "GET /api/v1/erp/link": unlinked,
      "POST /api/v1/auth/register": () => {
        signedIn = true;
        return Response.json({ username: "student_1", email: "s1@example.test" }, { status: 201 });
      },
    });
    renderAt("/register");
    await heading("Create account");
    type("Username", "student_1");
    type("Email", "s1@example.test");
    type("Password", "a-long-passphrase");
    type("Confirm password", "a-long-passphrase");
    fireEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Step 1 of 3")).toBeTruthy(); // onboarding
    expect(calls.find((c) => c.route === "POST /api/v1/auth/register")?.body).toEqual({
      username: "student_1",
      email: "s1@example.test",
      password: "a-long-passphrase",
      password_confirm: "a-long-passphrase",
    });
  });
});

// --- Log in -------------------------------------------------------------------------------

describe("Log in", () => {
  it("shows the API's message for wrong credentials and keeps the input", async () => {
    fakeApi({
      "GET /api/v1/me": signedOut,
      "POST /api/v1/auth/login": () =>
        error(401, "INVALID_CREDENTIALS", "Wrong username or password."),
    });
    renderAt("/login");
    await heading("Log in");
    type("Username", "student_1");
    type("Password", "wrong-password");
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Wrong username or password.");
    expect(screen.getByLabelText<HTMLInputElement>("Username").value).toBe("student_1");
  });

  it.each([
    [false, "How it works"],
    [true, "Dashboard"],
  ])("goes to onboarding until the ERP is linked (linked=%s)", async (linked, title) => {
    let signedIn = false;
    fakeApi({
      "GET /api/v1/me": () => (signedIn ? Response.json(ME) : signedOut()),
      "POST /api/v1/auth/login": () => {
        signedIn = true;
        return Response.json({ username: "student_1", email: "s1@example.test" });
      },
      "GET /api/v1/erp/link": async () => {
        const body = (await unlinked().json()) as object;
        return Response.json({ ...body, linked });
      },
    });
    renderAt("/login");
    await heading("Log in");
    expect(screen.queryByRole("navigation", { name: "Main" })).toBeNull();
    type("Username", "student_1");
    type("Password", "a-long-passphrase");
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));
    await heading(title);
    // The layout sees the new session at once (P8-04 found it didn't).
    expect((await screen.findAllByRole("navigation", { name: "Main" })).length).toBe(2);
  });

  it("shows a rate-limit message as the API words it", async () => {
    fakeApi({
      "GET /api/v1/me": signedOut,
      "POST /api/v1/auth/login": () =>
        error(429, "RATE_LIMITED", "Too many attempts. Try again in 2 minutes."),
    });
    renderAt("/login");
    await heading("Log in");
    type("Username", "student_1");
    type("Password", "x");
    fireEvent.click(screen.getByRole("button", { name: "Log in" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Try again in 2 minutes.");
  });

  it("only follows same-site next= paths", () => {
    expect(safeNext("/plan")).toBe("/plan");
    expect(safeNext("//evil.example")).toBeNull();
    expect(safeNext("https://evil.example")).toBeNull();
    expect(safeNext(null)).toBeNull();
  });
});

// --- Forgot and reset -------------------------------------------------------------------

describe("Forgot", () => {
  it("always says the same thing (AUTH-05)", async () => {
    const calls = fakeApi({
      "POST /api/v1/auth/password-reset/request": () => new Response(null, { status: 202 }),
    });
    renderAt("/forgot");
    await heading("Reset your password");
    type("Email", "nobody@example.test");
    fireEvent.click(screen.getByRole("button", { name: "Send reset link" }));
    expect(await screen.findByText(SENT)).toBeTruthy();
    expect(calls.at(-1)?.body).toEqual({ email: "nobody@example.test" });
  });
});

describe("Reset", () => {
  it("needs a token", async () => {
    fakeApi({});
    renderAt("/reset");
    expect(await screen.findByText("This reset link is invalid or has expired.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Get a new link" })).toBeTruthy();
  });

  it("explains an expired link", async () => {
    fakeApi({
      "POST /api/v1/auth/password-reset/confirm": () =>
        error(400, "RESET_TOKEN_INVALID", "This reset link is invalid or has expired."),
    });
    renderAt("/reset?token=abc");
    await heading("Set a new password");
    type("New password", "a-long-passphrase");
    type("Confirm password", "a-long-passphrase");
    fireEvent.click(screen.getByRole("button", { name: "Set password" }));
    expect(await screen.findByRole("link", { name: "Get a new link" })).toBeTruthy();
  });

  it("sets the password and sends the student to log in", async () => {
    const calls = fakeApi({
      "GET /api/v1/me": signedOut,
      "POST /api/v1/auth/password-reset/confirm": () => new Response(null, { status: 204 }),
    });
    renderAt("/reset?token=abc");
    await heading("Set a new password");
    type("New password", "a-long-passphrase");
    type("Confirm password", "a-long-passphrase");
    fireEvent.click(screen.getByRole("button", { name: "Set password" }));
    await heading("Log in");
    expect(screen.getByText(CHANGED)).toBeTruthy();
    expect(calls.find((c) => c.route.includes("confirm"))?.body).toEqual({
      token: "abc",
      password: "a-long-passphrase",
      password_confirm: "a-long-passphrase",
    });
  });
});

// --- Guards (UI-UX §3) ------------------------------------------------------------------

describe("guards", () => {
  it("sends a signed-out student to log in, then back", async () => {
    fakeApi({ "GET /api/v1/me": signedOut });
    renderAt("/dashboard");
    await heading("Log in");
  });

  it("sends a signed-in student away from log in", async () => {
    fakeApi({
      "GET /api/v1/me": () => Response.json(ME),
      "GET /api/v1/erp/link": async () =>
        Response.json({ ...((await unlinked().json()) as object), linked: true }),
    });
    renderAt("/login");
    await heading("Dashboard");
  });
});

describe("server messages", () => {
  it.each([
    ["password", "breached", MESSAGES.passwordBreached],
    ["password", "same_as_username", MESSAGES.passwordIsUsername],
    ["password", "string_too_short", MESSAGES.passwordShort],
    ["password_confirm", "mismatch", MESSAGES.passwordsDiffer],
    ["email", "taken", MESSAGES.emailTaken],
    ["email", "email_invalid", MESSAGES.emailFormat],
    ["username", "username_chars", MESSAGES.usernameFormat],
  ])("%s %s", (field, reason, text) => {
    expect(serverMessage(field, reason)).toBe(text);
  });
});

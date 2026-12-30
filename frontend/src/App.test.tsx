// The whole app: who sees the login page, and what signing in and out does.
import { act, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";
import { App } from "./App";
import { getSession, sessionRefused, startSession } from "./auth/session";
import { I18nProvider } from "./i18n/I18nProvider";
import type { Language } from "./i18n/messages";
import { STAGES, SUPERVISOR, XRAY_USER } from "./test/fixtures";
import { mockApi } from "./test/render";

function renderApp(path = "/", language: Language = "en") {
  return render(
    <I18nProvider language={language}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </I18nProvider>,
  );
}

async function signIn(username = "test-xray", password = "test-password-123") {
  await userEvent.type(screen.getByLabelText("Username"), username);
  await userEvent.type(screen.getByLabelText("Password"), password);
  await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
}

/** The Authorization header of each request to `url`. */
function tokensSent(fetchMock: ReturnType<typeof mockApi>, url: string) {
  return (fetchMock.mock.calls as unknown as [string, RequestInit][])
    .filter(([called]) => called === url)
    .map(([, init]) => new Headers(init.headers).get("Authorization"));
}

const LOGIN = { access_token: "token-1", expires_at: "2026-03-01T20:00:00Z", user: XRAY_USER };

describe("signing in", () => {
  it("shows only the login page, and asks the API for nothing, until signed in", () => {
    const fetchMock = mockApi({});
    renderApp("/departments");
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeVisible();
    expect(screen.queryByRole("link")).toBeNull();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("opens the page that was asked for, and sends the token with its requests", async () => {
    const fetchMock = mockApi({ "/auth/login": { body: LOGIN }, "/stages": { body: STAGES } });
    renderApp("/departments");
    await signIn(" test-xray ");

    expect(await screen.findByRole("heading", { name: "Departments" })).toBeVisible();
    const [, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit];
    expect(init.method).toBe("POST");
    expect(JSON.parse(init.body as string)).toEqual({
      username: "test-xray",
      password: "test-password-123",
    });
    expect(tokensSent(fetchMock, "/api/auth/login")).toEqual([null]);
    expect(tokensSent(fetchMock, "/api/stages")).toEqual(["Bearer token-1"]);
    // For this tab only: nothing is left for the next user of the computer.
    expect(JSON.stringify({ ...window.localStorage })).not.toContain("token-1");
  });

  it("explains a wrong password in the user's language and clears it", async () => {
    mockApi({ "/auth/login": { status: 401, body: { detail: "wrong username or password" } } });
    renderApp("/", "ar");
    await userEvent.type(screen.getByLabelText("اسم المستخدم"), "test-xray");
    await userEvent.type(screen.getByLabelText("كلمة المرور"), "wrong-password");
    await userEvent.click(screen.getByRole("button", { name: "دخول" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("كلمة المرور غير صحيحة");
    expect(screen.getByLabelText("كلمة المرور")).toHaveValue("");
    expect(screen.getByLabelText("اسم المستخدم")).toHaveValue("test-xray");
    expect(getSession()).toBeNull();
  });

  it.each([
    ["en", "Username", "Password", "Sign in", "minutes: 10"],
    ["ar", "اسم المستخدم", "كلمة المرور", "دخول", "بالدقائق: 10"],
  ] as const)(
    "says how long to wait after too many failed logins (%s)",
    async (language, username, password, button, wait) => {
      const body = { detail: "too many failed logins, try again later" };
      const headers = { "Retry-After": "541" };
      mockApi({ "/auth/login": { status: 429, body, headers } });
      renderApp("/", language);
      await userEvent.type(screen.getByLabelText(username), "test-xray");
      await userEvent.type(screen.getByLabelText(password), "test-password-123");
      await userEvent.click(screen.getByRole("button", { name: button }));
      expect(await screen.findByRole("alert")).toHaveTextContent(wait);
      expect(getSession()).toBeNull();
    },
  );

  it("does not blame the password when the server cannot be reached", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    renderApp();
    await signIn();
    expect(await screen.findByRole("alert")).toHaveTextContent("Could not reach the server");
    expect(screen.getByRole("button", { name: "Sign in" })).toBeEnabled();
  });

  it("ignores a stored login that cannot be read", () => {
    window.sessionStorage.setItem("session", "{broken");
    renderApp();
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeVisible();
  });
});

describe("the end of a login", () => {
  it("returns to the login page, and says why, when the API refuses the token", async () => {
    startSession({ token: "old", user: XRAY_USER });
    mockApi({ "/stages": { status: 401, body: { detail: "not signed in" } } });
    renderApp("/departments");
    expect(await screen.findByText(/Your login has ended/)).toBeVisible();
    expect(getSession()).toBeNull();

    mockApi({ "/auth/login": { body: LOGIN }, "/stages": { body: STAGES } });
    await signIn();
    expect(await screen.findByRole("heading", { name: "Departments" })).toBeVisible();
  });

  it("keeps a new login when an old token is refused late", () => {
    startSession({ token: "new", user: XRAY_USER });
    sessionRefused("old");
    expect(getSession()?.token).toBe("new");
  });

  it("signs out: revokes the token, forgets it, and leaves the page", async () => {
    startSession({ token: "token-1", user: XRAY_USER });
    const fetchMock = mockApi({ "/stages": { body: STAGES }, "/auth/logout": { body: null } });
    renderApp("/departments");
    await screen.findByRole("heading", { name: "Departments" });
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));

    expect(screen.getByRole("heading", { name: "Sign in" })).toBeVisible();
    expect(screen.queryByText(/Your login has ended/)).toBeNull();
    expect(getSession()).toBeNull();
    expect(tokensSent(fetchMock, "/api/auth/logout")).toEqual(["Bearer token-1"]);

    act(() => startSession({ token: "token-2", user: SUPERVISOR }));
    expect(screen.getByRole("heading", { name: "Find a container" })).toBeVisible();
  });

  it("signs out even when the server cannot be reached", async () => {
    startSession({ token: "token-1", user: XRAY_USER });
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    renderApp();
    await userEvent.click(screen.getByRole("button", { name: "Sign out" }));
    await waitFor(() => expect(getSession()).toBeNull());
    expect(screen.getByRole("heading", { name: "Sign in" })).toBeVisible();
  });
});

describe("the menu", () => {
  it("links a department user to their own board, and not to the reports", () => {
    startSession({ token: "token-1", user: XRAY_USER });
    renderApp();
    expect(screen.getByRole("link", { name: "My department" })).toHaveAttribute(
      "href",
      "/departments/customs_xray",
    );
    expect(screen.queryByRole("link", { name: "Release times" })).toBeNull();
    expect(screen.getByText("test-xray")).toBeVisible();
  });

  it("links a supervisor to the reports", () => {
    startSession({ token: "token-1", user: SUPERVISOR });
    renderApp();
    expect(screen.getByRole("link", { name: "Release times" })).toBeVisible();
    expect(screen.queryByRole("link", { name: "My department" })).toBeNull();
    expect(screen.getByText("Test Supervisor")).toBeVisible();
  });
});

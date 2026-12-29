import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";
import { startSession } from "../auth/session";
import { Layout } from "../components/Layout";
import { XRAY_USER } from "../test/fixtures";
import { I18nProvider } from "./I18nProvider";

describe("language switch", () => {
  it("switches to Arabic, right to left, and remembers it", async () => {
    window.localStorage.setItem("language", "en");
    startSession({ token: "test-token", user: XRAY_USER });
    render(
      <I18nProvider>
        <MemoryRouter>
          <Layout />
        </MemoryRouter>
      </I18nProvider>,
    );
    expect(document.documentElement).toHaveAttribute("dir", "ltr");

    await userEvent.click(screen.getByRole("button", { name: "العربية" }));

    expect(document.documentElement).toHaveAttribute("dir", "rtl");
    expect(screen.getByRole("link", { name: "الجهات" })).toBeVisible();
    expect(window.localStorage.getItem("language")).toBe("ar");
  });
});

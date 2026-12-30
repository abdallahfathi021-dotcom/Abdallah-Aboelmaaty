import { render } from "@testing-library/react";
import type { ReactElement } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { vi } from "vitest";
import { I18nProvider } from "../i18n/I18nProvider";
import type { Language } from "../i18n/messages";

export function renderAt(
  path: string,
  routePattern: string,
  element: ReactElement,
  language: Language = "en",
) {
  return render(
    <I18nProvider language={language}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route path={routePattern} element={element} />
          <Route path="*" element={<p>other page</p>} />
        </Routes>
      </MemoryRouter>
    </I18nProvider>,
  );
}

type Responses = Record<string, { status?: number; body: unknown; headers?: Record<string, string> }>;

/**
 * Replaces fetch. Each request URL (without the /api prefix) must be in
 * `responses`; anything else fails the test loudly.
 */
export function mockApi(responses: Responses) {
  const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input).replace(/^\/api/, "");
    const response = responses[url];
    if (!response) throw new Error(`unexpected request ${url}`);
    return new Response(JSON.stringify(response.body), {
      status: response.status ?? 200,
      headers: { "Content-Type": "application/json", ...response.headers },
    });
  });
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

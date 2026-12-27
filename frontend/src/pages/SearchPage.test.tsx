import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter, Route, Routes, useNavigate } from "react-router";
import { describe, expect, it } from "vitest";
import type { Container } from "../api/types";
import { I18nProvider } from "../i18n/I18nProvider";
import { mockApi, renderAt } from "../test/render";
import { SearchPage } from "./SearchPage";

function container(number: string, id: number): Container {
  return {
    id,
    number,
    size_type: "45G1",
    seal_number: null,
    package_count: 10,
    shipment_id: null,
  };
}

const input = () => screen.getByLabelText("Container number");

describe("SearchPage", () => {
  it("rejects a number with a wrong check digit", async () => {
    const fetchMock = mockApi({});
    renderAt("/", "/", <SearchPage />);
    await userEvent.type(input(), "ZZZU0000011");
    await userEvent.click(screen.getByRole("button", { name: "Search" }));
    expect(screen.getByText(/not a valid container number/)).toBeVisible();
    expect(input()).toHaveAttribute("aria-invalid", "true");
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("rejects a part that is too short to search for", async () => {
    const fetchMock = mockApi({});
    renderAt("/", "/", <SearchPage />);
    await userEvent.type(input(), "10{Enter}");
    expect(screen.getByText(/at least 3 letters or digits/)).toBeVisible();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it("opens the timeline of a valid number, normalized", async () => {
    renderAt("/", "/", <SearchPage />);
    await userEvent.type(input(), "zzzu 000001-0{Enter}");
    // The test router shows "other page" for any route but "/".
    expect(await screen.findByText("other page")).toBeVisible();
  });

  it("lists the containers matching part of a number", async () => {
    mockApi({
      "/containers?q=ZZU00&limit=21": {
        body: [container("ZZZU0000010", 1), container("ZZZU0000026", 2)],
      },
    });
    renderAt("/", "/", <SearchPage />);
    await userEvent.type(input(), "zzu 0-0{Enter}");
    expect(await screen.findByText("Containers matching ZZU00")).toBeVisible();
    const links = screen.getAllByRole("link");
    expect(links.map((link) => link.getAttribute("href"))).toEqual([
      "/containers/ZZZU0000010",
      "/containers/ZZZU0000026",
    ]);
    expect(screen.queryByText(/Only the first/)).toBeNull();
  });

  it("says when nothing matches", async () => {
    mockApi({ "/containers?q=9999&limit=21": { body: [] } });
    renderAt("/?q=9999", "/", <SearchPage />);
    expect(await screen.findByText("No registered container number contains 9999.")).toBeVisible();
  });

  it("says when there are more matches than it lists", async () => {
    const body = Array.from({ length: 21 }, (_, i) => container(`ZZZU${1000000 + i}`, i + 1));
    mockApi({ "/containers?q=ZZZU&limit=21": { body } });
    renderAt("/?q=ZZZU", "/", <SearchPage />);
    expect(await screen.findByText(/Only the first 20 are listed/)).toBeVisible();
    expect(screen.getAllByRole("link")).toHaveLength(20);
  });

  it("returns to the matches when going back from a container", async () => {
    mockApi({ "/containers?q=0010&limit=21": { body: [container("ZZZU0000010", 1)] } });
    function Timeline() {
      const navigate = useNavigate();
      return <button onClick={() => navigate(-1)}>back</button>;
    }
    render(
      <I18nProvider language="en">
        <MemoryRouter>
          <Routes>
            <Route path="/" element={<SearchPage />} />
            <Route path="/containers/:number" element={<Timeline />} />
          </Routes>
        </MemoryRouter>
      </I18nProvider>,
    );
    await userEvent.type(input(), "0010{Enter}");
    await userEvent.click(await screen.findByRole("link", { name: "ZZZU0000010" }));
    await userEvent.click(await screen.findByRole("button", { name: "back" }));
    expect(await screen.findByRole("link", { name: "ZZZU0000010" })).toBeVisible();
    expect(input()).toHaveValue("0010");
  });

  it("shows the earlier search again when going back to it", async () => {
    mockApi({
      "/containers?q=0010&limit=21": { body: [container("ZZZU0000010", 1)] },
      "/containers?q=0026&limit=21": { body: [container("ZZZU0000026", 2)] },
    });
    function Back() {
      const navigate = useNavigate();
      return <button onClick={() => navigate(-1)}>back</button>;
    }
    renderAt(
      "/?q=0010",
      "/",
      <>
        <SearchPage />
        <Back />
      </>,
    );
    await screen.findByRole("link", { name: "ZZZU0000010" });
    await userEvent.clear(input());
    await userEvent.type(input(), "0026{Enter}");
    await screen.findByRole("link", { name: "ZZZU0000026" });
    await userEvent.click(screen.getByRole("button", { name: "back" }));
    expect(await screen.findByRole("link", { name: "ZZZU0000010" })).toBeVisible();
    expect(input()).toHaveValue("0010");
  });
});

import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { renderAt } from "../test/render";
import { SearchPage } from "./SearchPage";

describe("SearchPage", () => {
  it("rejects a number with a wrong check digit", async () => {
    renderAt("/", "/", <SearchPage />);
    await userEvent.type(screen.getByLabelText("Container number"), "ZZZU0000011");
    await userEvent.click(screen.getByRole("button", { name: "Show path" }));
    expect(screen.getByText(/not a valid container number/)).toBeVisible();
    expect(screen.getByLabelText("Container number")).toHaveAttribute("aria-invalid", "true");
  });

  it("opens the timeline of a valid number, normalized", async () => {
    renderAt("/", "/", <SearchPage />);
    await userEvent.type(screen.getByLabelText("Container number"), "zzzu 000001-0{Enter}");
    // The test router shows "other page" for any route but "/".
    expect(await screen.findByText("other page")).toBeVisible();
  });
});

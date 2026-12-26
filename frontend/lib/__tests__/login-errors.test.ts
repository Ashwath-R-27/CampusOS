import { describe, expect, it } from "vitest";
import { getLoginErrorPresentation } from "../login-errors";

describe("getLoginErrorPresentation", () => {
  it("returns distinct titles and hints for all five core failure categories", () => {
    const cases = [
      ["invalid_credentials", "Wrong password"],
      ["portal_slow", "Portal timed out"],
      ["portal_unavailable", "Portal down"],
      ["portal_changed", "Portal form changed"],
      ["internal_error", "Server bug"],
    ] as const;

    const presentations = cases.map(([code, msg]) => getLoginErrorPresentation(code, msg));
    const titles = new Set(presentations.map((p) => p.title));
    const hints = new Set(presentations.map((p) => p.hint));

    expect(titles.size).toBe(5);
    expect(hints.size).toBe(5);
    expect(presentations[0].title).toMatch(/Password/i);
    expect(presentations[1].title).toMatch(/Timed Out/i);
    expect(presentations[2].title).toMatch(/Down/i);
    expect(presentations[3].title).toMatch(/Changed/i);
    expect(presentations[4].title).toMatch(/Server Error/i);
  });
});

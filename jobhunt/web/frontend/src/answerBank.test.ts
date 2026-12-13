import { describe, expect, it } from "vitest";
import { otherCompanies } from "./answerBank";

describe("otherCompanies", () => {
  it("names a company the job is not for", () => {
    expect(otherCompanies(["Globex Corporation"], "Ursa Major")).toEqual(["Globex Corporation"]);
  });
  it("does not warn about the job's own company, however it is spelled", () => {
    expect(otherCompanies(["Ursa Major", "Acme Labs"], "Ursa  Major, Inc.")).toEqual(["Acme Labs"]);
    expect(otherCompanies(["Acme"], "Acme Labs")).toEqual([]);
  });
  it("says nothing when the answer names no company", () => {
    expect(otherCompanies([], "Ursa Major")).toEqual([]);
  });
});

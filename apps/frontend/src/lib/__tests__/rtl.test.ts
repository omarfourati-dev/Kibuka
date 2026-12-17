import { describe, it, expect } from "vitest";
import { isRTL, getDir, getTextAlign } from "../rtl";

describe("isRTL", () => {
  it("returns true for Arabic", () => {
    expect(isRTL("ar")).toBe(true);
  });

  it("returns false for German", () => {
    expect(isRTL("de")).toBe(false);
  });

  it("returns false for French", () => {
    expect(isRTL("fr")).toBe(false);
  });

  it("returns false for English", () => {
    expect(isRTL("en")).toBe(false);
  });
});

describe("getDir", () => {
  it("returns rtl for Arabic", () => {
    expect(getDir("ar")).toBe("rtl");
  });

  it("returns ltr for German", () => {
    expect(getDir("de")).toBe("ltr");
  });

  it("returns ltr for French", () => {
    expect(getDir("fr")).toBe("ltr");
  });

  it("returns ltr for English", () => {
    expect(getDir("en")).toBe("ltr");
  });
});

describe("getTextAlign", () => {
  it("returns right for Arabic", () => {
    expect(getTextAlign("ar")).toBe("right");
  });

  it("returns left for German", () => {
    expect(getTextAlign("de")).toBe("left");
  });

  it("returns left for French", () => {
    expect(getTextAlign("fr")).toBe("left");
  });

  it("returns left for English", () => {
    expect(getTextAlign("en")).toBe("left");
  });
});

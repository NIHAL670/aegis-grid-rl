import { describe, expect, it } from "vitest";
import { money, num, pct, shortHash } from "./format";
import { backoff, wsUrl } from "./ws";
import { parseSeeds } from "@/pages/AgentLab";
import { can } from "./store";

describe("format", () => {
  it("formats money with magnitude suffixes and sign", () => {
    expect(money(0)).toBe("$0");
    expect(money(1500)).toBe("$1.5k");
    expect(money(-52_133_858, 2)).toBe("−$52.13M");
    expect(money(2.5e9)).toBe("$2.5B");
    expect(money(null)).toBe("—");
  });
  it("formats numbers, percentages and hashes", () => {
    expect(num(1234567).replace(/\D/g, "")).toBe("1234567"); // locale-agnostic grouping
    expect(pct(0.1234)).toBe("12.3%");
    expect(pct(undefined)).toBe("—");
    expect(shortHash("abcdef0123456789", 6)).toBe("abcdef…");
  });
});

describe("websocket helpers", () => {
  it("uses capped exponential backoff", () => {
    expect(backoff(0)).toBe(500);
    expect(backoff(1)).toBe(1000);
    expect(backoff(3)).toBe(4000);
    expect(backoff(20)).toBe(10000);
  });
  it("builds same-origin ws urls with resume parameters", () => {
    const u = wsUrl("/ws/simulations/abc", { token: "t k", since: 12 });
    expect(u).toMatch(/^ws:\/\/.+\/api\/v1\/ws\/simulations\/abc\?token=t\+k&since=12$/);
  });
});

describe("seed list parsing", () => {
  it("parses ranges and lists", () => {
    expect(parseSeeds("1-3")).toEqual([1, 2, 3]);
    expect(parseSeeds("1, 5,9")).toEqual([1, 5, 9]);
    expect(parseSeeds("4-6,10")).toEqual([4, 5, 6, 10]);
  });
  it("rejects malformed or huge input", () => {
    expect(parseSeeds("")).toBeNull();
    expect(parseSeeds("a-b")).toBeNull();
    expect(parseSeeds("5-1")).toBeNull();
    expect(parseSeeds("0-100000")).toBeNull();
  });
});

describe("client-side role gating mirrors server roles", () => {
  it("maps roles to capabilities", () => {
    expect(can("admin", "verify")).toBe(true);
    expect(can("researcher", "research")).toBe(true);
    expect(can("researcher", "verify")).toBe(false);
    expect(can("verifier", "research")).toBe(false);
    expect(can(null, "research")).toBe(false);
  });
});

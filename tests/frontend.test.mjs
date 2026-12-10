import { describe, expect, test } from "bun:test";
import { existsSync, readFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

import {
  calculateArtworkCode,
  calculateDaysSinceBirth,
  formatBytes,
  formatCount,
  slugifyTitle,
} from "../public/app.js";

const __dirname = dirname(fileURLToPath(import.meta.url));
const PUBLIC_DIR = resolve(__dirname, "../public");

describe("days-since-birth & artwork code calculation", () => {
  test("matches endless birthdate basis 03.11.1970", () => {
    expect(calculateDaysSinceBirth("1970-11-03")).toBe(0);
    expect(calculateDaysSinceBirth("2026-12-10")).toBe(20491);
    expect(calculateArtworkCode("SOL", "2026-12-10")).toEqual({
      code: "SOL_20491",
      days: 20491,
      year: 2026,
    });
    expect(calculateArtworkCode("pen", "2026-12-10")).toEqual({
      code: "PEN_20491",
      days: 20491,
      year: 2026,
    });
  });

  test("returns null for empty or invalid dates", () => {
    expect(calculateDaysSinceBirth("")).toBeNull();
    expect(calculateDaysSinceBirth("1969-12-31")).toBeNull();
    expect(calculateArtworkCode("SOL", "")).toBeNull();
  });

  test("slugifyTitle converts German umlauts cleanly", () => {
    expect(slugifyTitle("Luzern See · Frühling")).toBe("Luzern-See-Fruehling");
    expect(slugifyTitle("Größe & Öl")).toBe("Groesse-Oel");
  });

  test("formatting helpers", () => {
    expect(formatBytes(512)).toBe("512 B");
    expect(formatBytes(2048)).toBe("2.0 KB");
    expect(formatBytes(5 * 1024 * 1024)).toBe("5.0 MB");
    expect(formatCount(3)).toBe("03");
  });
});

describe("PWA & static assets invariants", () => {
  test("index.html is German, mobile-first, and uses zero external assets", () => {
    const html = readFileSync(resolve(PUBLIC_DIR, "index.html"), "utf-8");
    expect(html).toContain('lang="de"');
    expect(html).toContain('rel="manifest"');
    expect(html).not.toMatch(/(?:src|href)=["']https?:\/\/(?!192\.168\.0\.165)/i);
  });

  test("sw.js precaches only existing files", () => {
    const sw = readFileSync(resolve(PUBLIC_DIR, "sw.js"), "utf-8");
    const block = sw.match(/APP_SHELL\s*=\s*\[([\s\S]*?)\];/);
    expect(block).not.toBeNull();
    const assets = [...block[1].matchAll(/"([^"]+)"/g)].map((m) => m[1]);
    for (const a of assets) {
      const clean = a.split("?")[0];
      const target = clean === "./" ? "index.html" : clean.replace(/^\.\//, "");
      expect(existsSync(resolve(PUBLIC_DIR, target))).toBe(true);
    }
  });
});

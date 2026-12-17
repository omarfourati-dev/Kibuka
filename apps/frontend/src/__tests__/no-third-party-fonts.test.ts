/**
 * TDD RED: Google Fonts übertrug beim Seitenaufruf die IP-Adresse an Google,
 * ohne Einwilligung. Die Schriften liegen längst im eigenen Bundle
 * (@fontsource, main.tsx).
 */
import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { expect, it } from "vitest";

it.each(["index.html", "nginx.conf"])("%s uses no Google Fonts", (file) => {
  const text = readFileSync(resolve(__dirname, "../..", file), "utf8");
  expect(text).not.toMatch(/fonts\.(googleapis|gstatic)\.com/);
});

import { defineConfig } from "vitest/config";

/**
 * Unit tests only, no DOM.
 *
 * What is worth testing here is the logic that decides what gets drawn and what
 * is connected to what - pure functions over plain data. Rendering a WebGL
 * canvas under test would be slow, flaky, and would still not catch the bugs
 * this codebase actually produced, which were all arithmetic and set logic that
 * looked perfectly fine on screen.
 */
export default defineConfig({
  test: {
    environment: "node",
    include: ["src/**/*.test.ts"],
  },
});

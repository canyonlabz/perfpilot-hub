import { fileURLToPath } from "node:url";
import { defineConfig } from "vitest/config";

const ui = fileURLToPath(new URL(".", import.meta.url));
const tests = "../../../tests/agent_framework/frontend/ui";

export default defineConfig({
  resolve: {
    alias: { "@": ui },
    // The test files live outside the UI's node_modules tree.
    dedupe: ["react", "react-dom", "@testing-library/react", "next", "@copilotkit/runtime", "@ag-ui/client", "@copilotkit/react-core"],
  },
  oxc: { jsx: { runtime: "automatic" } },
  server: { fs: { allow: [ui, tests] } },
  test: {
    // Use jsdom's per-window storage instead of Node 25's file-backed global.
    execArgv: ["--no-experimental-webstorage"],
    environment: "jsdom",
    include: [tests + "/**/*.test.{ts,tsx}"],
  },
});

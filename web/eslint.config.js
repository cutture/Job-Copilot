import js from "@eslint/js";
import tseslint from "typescript-eslint";

export default tseslint.config(
  // Build output, so `eslint .` lints only the source.
  { ignores: ["dist/"] },
  js.configs.recommended,
  ...tseslint.configs.recommended,
  // Screens go through src/api.ts, so every failed request shows a message.
  {
    files: ["src/**/*.{ts,tsx}"],
    ignores: ["src/api.ts", "src/**/*.test.{ts,tsx}"],
    rules: {
      "no-restricted-globals": ["error", { name: "fetch", message: "Use load, send or download from src/api.ts." }],
      "no-restricted-properties": [
        "error",
        { object: "window", property: "fetch", message: "Use load, send or download from src/api.ts." },
      ],
    },
  },
);

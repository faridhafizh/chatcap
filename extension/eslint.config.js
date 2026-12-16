// Flat ESLint config (ESLint 9+). Shared by source, entry points and tests.
import js from "@eslint/js";
import globals from "globals";

export default [
  {
    ignores: ["_metadata/**", "icons/**", "node_modules/**"],
  },
  js.configs.recommended,
  {
    files: ["**/*.js", "**/*.mjs"],
    languageOptions: {
      ecmaVersion: "latest",
      sourceType: "module",
      globals: {
        ...globals.browser,
        ...globals.node,
        chrome: "readonly",
      },
    },
    rules: {
      // Allow intentionally unused callback args (e.g. `(err) =>` placeholders).
      "no-unused-vars": [
        "warn",
        { argsIgnorePattern: "^_", varsIgnorePattern: "^_" },
      ],
      "no-console": "off",
      // Emoji regexes intentionally contain combined Unicode ranges.
      "no-misleading-character-class": "off",
    },
  },
];

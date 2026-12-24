import js from "@eslint/js";
import globals from "globals";

export default [
  { ignores: ["node_modules/", "test/**/fixtures/", "coverage/"] },
  js.configs.recommended,
  {
    files: ["**/*.mjs"],
    languageOptions: { ecmaVersion: 2024, sourceType: "module", globals: globals.node },
    rules: {
      "no-unused-vars": ["error", { argsIgnorePattern: "^_", varsIgnorePattern: "^_" }],
      "no-control-regex": "off",
      eqeqeq: "error",
      "no-restricted-properties": ["error", { object: "child_process", property: "exec", message: "Use execFile or spawn with an argument array." }],
    },
  },
];

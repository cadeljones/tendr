import eslint from "@eslint/js";
import hooks from "eslint-plugin-react-hooks";
import tseslint from "typescript-eslint";

export default tseslint.config(
  { ignores: ["**/dist/**", "**/schema.generated.ts"] },
  eslint.configs.recommended,
  tseslint.configs.recommended,
  {
    files: ["**/*.tsx"],
    plugins: { "react-hooks": hooks },
    rules: hooks.configs.recommended.rules,
  },
  {
    files: [
      "provider/**/*.{ts,tsx}",
      "triage/**/*.{ts,tsx}",
      "shared/**/*.{ts,tsx}",
    ],
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            "@tendr/provider",
            "@tendr/triage",
            "**/provider/**",
            "**/triage/**",
            "**/shared/src/**",
          ],
        },
      ],
    },
  },
);

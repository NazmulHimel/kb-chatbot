import nextVitals from "eslint-config-next/core-web-vitals";
import nextTs from "eslint-config-next/typescript";
import prettier from "eslint-config-prettier/flat";
import { defineConfig, globalIgnores } from "eslint/config";

export default defineConfig([
    ...nextVitals,
    ...nextTs,
    {
        files: ["**/*.{ts,tsx}"],
        languageOptions: { parserOptions: { projectService: true } },
        rules: {
            // A forgotten `await` hides errors; in the chat it would also lose the end of an answer.
            "@typescript-eslint/no-floating-promises": "error",
            "@typescript-eslint/no-misused-promises": [
                "error",
                { checksVoidReturn: { attributes: false } },
            ],
            "@typescript-eslint/switch-exhaustiveness-check": "error",
            "@typescript-eslint/no-explicit-any": "error",
            // `const { node, ...props } = ...` is how a prop is left out before spreading the rest.
            "@typescript-eslint/no-unused-vars": ["error", { ignoreRestSiblings: true }],
            "no-console": "error",
        },
    },
    prettier,
    globalIgnores([".next/**", "coverage/**", "next-env.d.ts", "src/lib/api/schema.d.ts"]),
]);

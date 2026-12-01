import nextVitals from "eslint-config-next/core-web-vitals"
import nextTs from "eslint-config-next/typescript"

// The generated shadcn primitives in components/ui are third-party style code and are not linted.
const config = [
  ...nextVitals,
  ...nextTs,
  { ignores: ["components/ui/**", "hooks/use-toast.ts", "hooks/use-mobile.ts", ".next/**", "node_modules/**", "next-env.d.ts"] },
  {
    rules: {
      // the product's own rules: a stray any would hide an API mismatch the type check exists to catch
      "@typescript-eslint/no-explicit-any": "warn",
      // This rule flags the ordinary ways a screen stays in step with something outside React: the URL hash,
      // sessionStorage, and the load / reload lifecycle of a request. Those are deliberate here and are
      // covered by tests; the rule stays on as a warning so a NEW use gets looked at.
      "react-hooks/set-state-in-effect": "warn",
    },
  },
]

export default config

import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [
      js.configs.recommended,
      tseslint.configs.recommended,
      reactHooks.configs.flat.recommended,
      reactRefresh.configs.vite,
    ],
    languageOptions: {
      globals: globals.browser,
    },
    rules: {
      // P1-T13 acceptance 1: no `any` anywhere.
      '@typescript-eslint/no-explicit-any': 'error',
      // FR-SRC-7 / SEC-XSS-06: no raw HTML path to the DOM, and no inline style attributes
      // (the production CSP is `style-src 'self'`, src/security/csp.ts).
      'no-restricted-syntax': [
        'error',
        {
          selector: "JSXAttribute[name.name='dangerouslySetInnerHTML']",
          message: 'Raw HTML is banned (FR-SRC-7). Render sanitized node trees with <SafeContent>.',
        },
        {
          selector: "Property[key.name='dangerouslySetInnerHTML']",
          message: 'Raw HTML is banned (FR-SRC-7). Render sanitized node trees with <SafeContent>.',
        },
        {
          selector: "Property[key.value='dangerouslySetInnerHTML']",
          message: 'Raw HTML is banned (FR-SRC-7). Render sanitized node trees with <SafeContent>.',
        },
        {
          selector: "JSXAttribute[name.name='srcDoc']",
          message: 'iframe srcDoc renders raw HTML (FR-SRC-7).',
        },
        {
          selector: "JSXAttribute[name.name='style']",
          message: "Inline styles break the strict CSP (style-src 'self'). Use Tailwind classes.",
        },
        {
          selector: "MemberExpression[property.name='innerHTML']",
          message: 'innerHTML is banned (FR-SRC-7).',
        },
        {
          selector: "MemberExpression[property.name='outerHTML']",
          message: 'outerHTML is banned (FR-SRC-7).',
        },
        {
          selector: "MemberExpression[computed=true][property.value=/^(inner|outer)HTML$/]",
          message: 'innerHTML/outerHTML are banned (FR-SRC-7), including computed access.',
        },
        {
          selector:
            "CallExpression[callee.property.name=/^(insertAdjacentHTML|write|writeln|createContextualFragment|setHTMLUnsafe|parseFromString)$/]",
          message: 'HTML-parsing DOM APIs are banned (FR-SRC-7). Render React elements only.',
        },
        {
          selector:
            "CallExpression[callee.computed=true][callee.property.value=/^(insertAdjacentHTML|write|writeln|createContextualFragment|setHTMLUnsafe|parseFromString)$/]",
          message: 'HTML-parsing DOM APIs are banned (FR-SRC-7). Render React elements only.',
        },
      ],
      // FR-AUTH-3.1: no tokens (or anything else) in JS-readable persistent storage.
      'no-restricted-globals': [
        'error',
        { name: 'localStorage', message: 'Web storage is banned (FR-AUTH-3.1).' },
        { name: 'sessionStorage', message: 'Web storage is banned (FR-AUTH-3.1).' },
      ],
      'no-restricted-properties': [
        'error',
        { object: 'window', property: 'localStorage', message: 'Web storage is banned (FR-AUTH-3.1).' },
        { object: 'window', property: 'sessionStorage', message: 'Web storage is banned (FR-AUTH-3.1).' },
        { object: 'globalThis', property: 'localStorage', message: 'Web storage is banned (FR-AUTH-3.1).' },
        { object: 'globalThis', property: 'sessionStorage', message: 'Web storage is banned (FR-AUTH-3.1).' },
        { object: 'self', property: 'localStorage', message: 'Web storage is banned (FR-AUTH-3.1).' },
        { object: 'self', property: 'sessionStorage', message: 'Web storage is banned (FR-AUTH-3.1).' },
        { object: 'document', property: 'cookie', message: 'The session cookie is HttpOnly; do not touch document.cookie.' },
      ],
    },
  },
])

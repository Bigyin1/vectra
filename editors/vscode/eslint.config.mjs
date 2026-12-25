import js from '@eslint/js';
import { defineConfig } from 'eslint/config';
import globals from 'globals';
import ts from 'typescript-eslint';

export default defineConfig(
    { ignores: ['out/**'] },
    {
        files: ['src/**/*.ts'],
        extends: [js.configs.recommended, ts.configs.strictTypeChecked],
        languageOptions: {
            parserOptions: { projectService: true, tsconfigRootDir: import.meta.dirname },
        },
        rules: {
            '@typescript-eslint/no-floating-promises': ['error', { checkThenables: true, ignoreVoid: false }],
            '@typescript-eslint/no-unsafe-type-assertion': 'error',
            '@typescript-eslint/switch-exhaustiveness-check': 'error',
            '@typescript-eslint/consistent-type-imports': 'error',
            'eqeqeq': 'error',
        },
    },
    {
        // TypeScript keeps AbortSignal.aborted narrowed across await even when a user cancels.
        files: ['src/extension.ts', 'src/revisions.ts'],
        rules: { '@typescript-eslint/no-unnecessary-condition': 'off' },
    },
    {
        files: ['test/**/*.cjs', 'eslint.config.mjs'],
        extends: [js.configs.recommended],
        languageOptions: { globals: globals.node },
    },
);

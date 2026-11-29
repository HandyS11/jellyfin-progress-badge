import { defineConfig } from 'eslint/config';
import js from '@eslint/js';
import sonarjs from 'eslint-plugin-sonarjs';
import globals from 'globals';

export default defineConfig(
  { ignores: ['node_modules/', 'coverage/'] },
  {
    // The deployed script: one classic browser script (no modules). It also exports its pure
    // functions through `module` when loaded by Node for the tests.
    files: ['progress-badge.js'],
    extends: [js.configs.recommended, sonarjs.configs.recommended],
    languageOptions: {
      ecmaVersion: 2017, // LG webOS 6 ships Chromium 79: no ?. or ?? in the deployed script
      sourceType: 'script',
      globals: { ...globals.browser, module: 'readonly' },
    },
  },
  {
    files: ['test/**/*.js'],
    extends: [js.configs.recommended, sonarjs.configs.recommended],
    languageOptions: { sourceType: 'commonjs', globals: globals.node },
  },
  {
    files: ['eslint.config.mjs'],
    extends: [js.configs.recommended],
    languageOptions: { sourceType: 'module' },
  },
);

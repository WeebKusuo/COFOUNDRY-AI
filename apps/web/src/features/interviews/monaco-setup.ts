// Loaded lazily (dynamic import) only when the coding round opens. The CSP nonce hook must be
// installed before Monaco creates its runtime <style> elements, so its side-effect module is the
// first import (imports evaluate in order; statements between them would run after all of them).
import '../../lib/csp-nonce-install';
import * as monaco from 'monaco-editor/editor/editor.api';
import 'monaco-editor/languages/definitions/javascript/register';
import 'monaco-editor/languages/definitions/python/register';
import EditorWorker from 'monaco-editor/editor/editor.worker?worker';

(self as unknown as { MonacoEnvironment: { getWorker: () => Worker } }).MonacoEnvironment = {
  // Only the generic editor worker is bundled (bundled locally, same origin; no CDN, no language
  // servers).
  getWorker: () => new EditorWorker(),
};

/**
 * Editor theme matching the application tokens (styles/index.css): sunk surface, hairline
 * gutter, coral cursor and selection, IBM Plex Mono. Defined once, when Monaco first loads.
 */
export const COFOUNDRY_THEME = 'cofoundry-dark';
monaco.editor.defineTheme(COFOUNDRY_THEME, {
  base: 'vs-dark',
  inherit: true,
  rules: [
    { token: 'comment', foreground: '97948b', fontStyle: 'italic' },
    { token: 'keyword', foreground: 'f2834c' },
    { token: 'string', foreground: '86c7a0' },
    { token: 'number', foreground: 'e3b25e' },
    { token: 'type', foreground: 'b3a3ff' },
  ],
  colors: {
    'editor.background': '#181816',
    'editor.foreground': '#f3f0e9',
    'editorLineNumber.foreground': '#716e66',
    'editorLineNumber.activeForeground': '#aaa79f',
    'editorCursor.foreground': '#f2834c',
    'editor.selectionBackground': '#f2834c40',
    'editor.inactiveSelectionBackground': '#f2834c20',
    'editor.lineHighlightBackground': '#1e1e1b',
    'editor.lineHighlightBorder': '#00000000',
    'editorIndentGuide.background1': '#3b3b36',
    'editorWidget.background': '#1e1e1b',
    'editorWidget.border': '#3b3b36',
    'scrollbarSlider.background': '#3b3b3680',
    'scrollbarSlider.hoverBackground': '#716e6680',
  },
});

export { monaco };

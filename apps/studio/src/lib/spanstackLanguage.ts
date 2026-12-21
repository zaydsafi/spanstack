// Monaco integration for the Spanstack language (.spans):
//   - language registration + Monarch tokenizer (syntax highlighting)
//   - language configuration (brackets, comments, auto-closing)
//   - "spanstack-dark" editor theme in the brand palette
//   - completion + hover providers that call the Studio backend
//     (/api/editor/*, the same engine behind `spanstack lsp`)
//   - diagnostics -> Monaco markers helper
//
// The keyword/type lists mirror the Milestone 4 language surface
// (classes, interfaces, enums, structs, traits, match, async, gradual
// types with List[T] / Dict[K, V] / T? null-safety).

import type * as Monaco from "monaco-editor";
import { editorApi } from "./api";
import type { Diagnostic } from "./types";

export const SPANSTACK_LANGUAGE_ID = "spanstack";
export const SPANSTACK_THEME = "spanstack-dark";

const KEYWORDS = [
  "async", "await", "break", "class", "const", "continue", "else", "enum",
  "export", "extends", "false", "fn", "for", "from", "if", "impl",
  "import", "in", "interface", "let", "match", "new", "null", "private",
  "pub", "public", "return", "self", "static", "struct", "throw", "trait",
  "true", "try", "catch", "type", "use", "var", "while", "yield",
];

const TYPE_KEYWORDS = [
  "bool", "float", "int", "str", "string", "void", "List", "Dict", "Set",
  "Optional", "Result", "Promise",
];

let registered = false;

export function registerSpanstackLanguage(monaco: typeof Monaco): void {
  if (registered) return;
  registered = true;

  monaco.languages.register({
    id: SPANSTACK_LANGUAGE_ID,
    extensions: [".spans"],
    aliases: ["Spanstack", "spanstack"],
    mimetypes: ["text/x-spanstack"],
  });

  monaco.languages.setLanguageConfiguration(SPANSTACK_LANGUAGE_ID, {
    comments: { lineComment: "//", blockComment: ["/*", "*/"] },
    brackets: [
      ["{", "}"],
      ["[", "]"],
      ["(", ")"],
    ],
    autoClosingPairs: [
      { open: "{", close: "}" },
      { open: "[", close: "]" },
      { open: "(", close: ")" },
      { open: '"', close: '"', notIn: ["string"] },
      { open: "'", close: "'", notIn: ["string", "comment"] },
    ],
    surroundingPairs: [
      { open: "{", close: "}" },
      { open: "[", close: "]" },
      { open: "(", close: ")" },
      { open: '"', close: '"' },
      { open: "'", close: "'" },
    ],
    indentationRules: {
      increaseIndentPattern: /\{[^}]*$/,
      decreaseIndentPattern: /^\s*\}/,
    },
  });

  monaco.languages.setMonarchTokensProvider(SPANSTACK_LANGUAGE_ID, {
    keywords: KEYWORDS,
    typeKeywords: TYPE_KEYWORDS,
    operators: [
      "=", ">", "<", "!", "~", "?", ":", "==", "<=", ">=", "!=", "&&",
      "||", "++", "--", "+", "-", "*", "/", "&", "|", "^", "%", "<<",
      ">>", "+=", "-=", "*=", "/=", "=>", "->", "?.", "??",
    ],
    symbols: /[=><!~?:&|+\-*\/^%]+/,
    escapes: /\\(?:[abfnrtv\\"']|x[0-9A-Fa-f]{1,4}|u[0-9A-Fa-f]{4})/,
    tokenizer: {
      root: [
        [/[A-Z][\w$]*/, "type.identifier"],
        [
          /[a-z_$][\w$]*/,
          {
            cases: {
              "@keywords": "keyword",
              "@typeKeywords": "type",
              "@default": "identifier",
            },
          },
        ],
        { include: "@whitespace" },
        [/[{}()\[\]]/, "@brackets"],
        [/[<>](?!@symbols)/, "@brackets"],
        [
          /@symbols/,
          { cases: { "@operators": "operator", "@default": "" } },
        ],
        [/@[a-zA-Z_][\w]*/, "annotation"],
        [/\d*\.\d+([eE][-+]?\d+)?/, "number.float"],
        [/\d+/, "number"],
        [/[;,.]/, "delimiter"],
        [/"([^"\\]|\\.)*$/, "string.invalid"],
        [/"/, "string", "@string"],
        [/'[^\\']'/, "string"],
        [/'/, "string.invalid"],
      ],
      whitespace: [
        [/[ \t\r\n]+/, "white"],
        [/\/\*/, "comment", "@comment"],
        [/\/\/.*$/, "comment"],
      ],
      comment: [
        [/[^\/*]+/, "comment"],
        [/\/\*/, "comment", "@push"],
        [/\*\//, "comment", "@pop"],
        [/[\/*]/, "comment"],
      ],
      string: [
        [/[^\\"]+/, "string"],
        [/@escapes/, "string.escape"],
        [/\\./, "string.escape.invalid"],
        [/"/, "string", "@pop"],
      ],
    },
  });

  monaco.editor.defineTheme(SPANSTACK_THEME, {
    base: "vs-dark",
    inherit: true,
    rules: [
      { token: "keyword", foreground: "8B5CF6", fontStyle: "bold" },
      { token: "type", foreground: "06B6D4" },
      { token: "type.identifier", foreground: "06B6D4" },
      { token: "string", foreground: "A5F3FC" },
      { token: "number", foreground: "F0ABFC" },
      { token: "comment", foreground: "64748B", fontStyle: "italic" },
      { token: "annotation", foreground: "6366F1" },
      { token: "operator", foreground: "C4B5FD" },
      { token: "identifier", foreground: "F8FAFC" },
    ],
    colors: {
      "editor.background": "#101426",
      "editor.foreground": "#F8FAFC",
      "editorLineNumber.foreground": "#475569",
      "editorLineNumber.activeForeground": "#06B6D4",
      "editorCursor.foreground": "#06B6D4",
      "editor.selectionBackground": "#6366F155",
      "editor.inactiveSelectionBackground": "#6366F133",
      "editor.lineHighlightBackground": "#161B33",
      "editorIndentGuide.background1": "#262D52",
      "editorWidget.background": "#161B33",
      "editorWidget.border": "#262D52",
      "editorSuggestWidget.selectedBackground": "#6366F1",
    },
  });

  registerProviders(monaco);
}

function pathFromModel(model: Monaco.editor.ITextModel): string {
  // Models are created with a workspace-relative path as the URI path.
  return decodeURIComponent(model.uri.path.replace(/^\//, ""));
}

function registerProviders(monaco: typeof Monaco): void {
  monaco.languages.registerCompletionItemProvider(SPANSTACK_LANGUAGE_ID, {
    triggerCharacters: ["."],
    async provideCompletionItems(model, position) {
      const word = model.getWordUntilPosition(position);
      const range: Monaco.IRange = {
        startLineNumber: position.lineNumber,
        endLineNumber: position.lineNumber,
        startColumn: word.startColumn,
        endColumn: word.endColumn,
      };
      try {
        const { items } = await editorApi.completions(
          pathFromModel(model),
          model.getValue(),
          position.lineNumber,
          position.column,
        );
        return {
          suggestions: items.map((item) => ({
            label: item.label,
            kind: completionKind(monaco, item.kind),
            detail: item.detail,
            documentation: item.documentation,
            insertText: item.insertText ?? item.label,
            range,
          })),
        };
      } catch {
        // Backend offline: fall back to keyword completions so the
        // editor stays useful in pure-frontend dev mode.
        return {
          suggestions: [...KEYWORDS, ...TYPE_KEYWORDS].map((label) => ({
            label,
            kind: monaco.languages.CompletionItemKind.Keyword,
            insertText: label,
            range,
          })),
        };
      }
    },
  });

  monaco.languages.registerHoverProvider(SPANSTACK_LANGUAGE_ID, {
    async provideHover(model, position) {
      try {
        const { contents } = await editorApi.hover(
          pathFromModel(model),
          model.getValue(),
          position.lineNumber,
          position.column,
        );
        if (!contents) return null;
        return { contents: [{ value: contents }] };
      } catch {
        return null;
      }
    },
  });
}

function completionKind(
  monaco: typeof Monaco,
  kind: string | undefined,
): Monaco.languages.CompletionItemKind {
  const kinds = monaco.languages.CompletionItemKind;
  switch ((kind ?? "").toLowerCase()) {
    case "function":
    case "method":
      return kinds.Function;
    case "class":
      return kinds.Class;
    case "interface":
      return kinds.Interface;
    case "variable":
      return kinds.Variable;
    case "field":
    case "property":
      return kinds.Field;
    case "module":
      return kinds.Module;
    case "keyword":
      return kinds.Keyword;
    case "snippet":
      return kinds.Snippet;
    default:
      return kinds.Text;
  }
}

/** Apply backend diagnostics to a model as Monaco markers. */
export function applyDiagnostics(
  monaco: typeof Monaco,
  model: Monaco.editor.ITextModel,
  diagnostics: Diagnostic[],
): void {
  const severity = {
    error: monaco.MarkerSeverity.Error,
    warning: monaco.MarkerSeverity.Warning,
    info: monaco.MarkerSeverity.Info,
    hint: monaco.MarkerSeverity.Hint,
  } as const;
  monaco.editor.setModelMarkers(
    model,
    "spanstack",
    diagnostics.map((d) => ({
      severity: severity[d.severity],
      message: d.message,
      source: d.source ?? "spanstack",
      code: d.code,
      startLineNumber: d.line,
      startColumn: d.column,
      endLineNumber: d.endLine ?? d.line,
      endColumn: d.endColumn ?? d.column + 1,
    })),
  );
}

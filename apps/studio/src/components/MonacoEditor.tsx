import { useEffect, useRef } from "react";
import * as monaco from "monaco-editor";
import editorWorker from "monaco-editor/esm/vs/editor/editor.worker?worker";
import { SPANSTACK_THEME, applyDiagnostics, registerSpanstackLanguage } from "../lib/spanstackLanguage";
import type { Diagnostic, OpenTab } from "../lib/types";

// Monaco needs a worker for its core editor services. Language-specific
// workers (TS/JSON/CSS) are intentionally not bundled in the foundation:
// Spanstack intelligence comes from the backend (/api/editor/*, `spanstack lsp`).
self.MonacoEnvironment = {
  getWorker: () => new editorWorker(),
};

registerSpanstackLanguage(monaco);

interface Props {
  tab: OpenTab;
  diagnostics: Diagnostic[];
  onChange(path: string, content: string): void;
  onSave(path: string): void;
  onCursor(line: number, column: number): void;
}

export default function MonacoEditor({ tab, diagnostics, onChange, onSave, onCursor }: Props) {
  const containerRef = useRef<HTMLDivElement>(null);
  const editorRef = useRef<monaco.editor.IStandaloneCodeEditor | null>(null);
  const modelRef = useRef<monaco.editor.ITextModel | null>(null);
  // Latest callbacks without re-creating the editor on every render.
  const callbacks = useRef({ onChange, onSave, onCursor });
  callbacks.current = { onChange, onSave, onCursor };
  const pathRef = useRef(tab.path);
  pathRef.current = tab.path;

  useEffect(() => {
    if (!containerRef.current) return;
    const editor = monaco.editor.create(containerRef.current, {
      theme: SPANSTACK_THEME,
      automaticLayout: true,
      fontFamily: "'JetBrains Mono', ui-monospace, Menlo, Consolas, monospace",
      fontSize: 13.5,
      lineHeight: 20,
      minimap: { enabled: true },
      smoothScrolling: true,
      tabSize: 4,
      wordWrap: "off",
      renderWhitespace: "selection",
      bracketPairColorization: { enabled: true },
    });
    editorRef.current = editor;
    editor.addCommand(monaco.KeyMod.CtrlCmd | monaco.KeyCode.KeyS, () =>
      callbacks.current.onSave(pathRef.current),
    );
    const cursorSub = editor.onDidChangeCursorPosition((e) =>
      callbacks.current.onCursor(e.position.lineNumber, e.position.column),
    );
    return () => {
      cursorSub.dispose();
      editor.dispose();
      editorRef.current = null;
    };
  }, []);

  // Swap models when the active tab changes; keep one model per path so
  // undo history and view state survive tab switches.
  useEffect(() => {
    const editor = editorRef.current;
    if (!editor) return;
    const uri = monaco.Uri.parse(`spanstack:///${tab.path}`);
    let model = monaco.editor.getModel(uri);
    if (!model) {
      model = monaco.editor.createModel(tab.content, tab.language, uri);
    } else if (model.getValue() !== tab.content && !tab.dirty) {
      // External reload of a clean tab.
      model.setValue(tab.content);
    }
    modelRef.current = model;
    editor.setModel(model);
    editor.focus();

    const changeSub = model.onDidChangeContent(() =>
      callbacks.current.onChange(tab.path, model!.getValue()),
    );
    return () => changeSub.dispose();
    // tab.content/dirty are intentionally not deps: typing updates App
    // state, which must not reset the model mid-edit.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab.path, tab.language]);

  useEffect(() => {
    if (modelRef.current) applyDiagnostics(monaco, modelRef.current, diagnostics);
  }, [diagnostics, tab.path]);

  return <div ref={containerRef} className="min-h-0 flex-1" aria-label={`Editor: ${tab.path}`} />;
}

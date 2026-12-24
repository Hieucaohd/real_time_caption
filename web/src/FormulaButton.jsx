import { useLayoutEffect, useMemo, useRef, useState } from "react";
import { Copy, CornerDownLeft, History, Sigma, X } from "lucide-react";
import { useLocale } from "./locale";
import { copyText } from "./copyText";
import { formulaSelection, formulaMarkdown, insertFormula, recentFormulas, rememberFormula, singleLineLatex } from "./formulas";
import { templates } from "./formulaTemplates";
import { mathHtml } from "./QuestionText";

export default function FormulaButton({ inputRef, onChange, disabled, label }) {
  const { t } = useLocale();
  const [selection, setSelection] = useState(null);
  const title = label || t("Soạn công thức");
  function open() {
    const input = inputRef.current;
    const { value, selectionStart, selectionEnd } = input;
    setSelection({ ...formulaSelection(value, selectionStart, selectionEnd), selectionStart, selectionEnd });
  }
  function finish(markdown) {
    const input = inputRef.current;
    const next = markdown && insertFormula(input.value, selection, markdown);
    if (next) onChange(next.text);
    setSelection(null);
    requestAnimationFrame(() => {
      if (!input.isConnected) return;
      input.focus();
      input.setSelectionRange(next?.caret ?? selection.selectionStart, next?.caret ?? selection.selectionEnd);
    });
  }
  return <>
    <button type="button" className="formula-trigger" disabled={disabled} title={title} aria-label={title}
      aria-haspopup="dialog" onClick={open}><Sigma size={17} /></button>
    {selection && <FormulaDialog initial={selection} finish={finish} disabled={disabled} inputRef={inputRef} />}
  </>;
}

function FormulaDialog({ initial, finish, disabled, inputRef }) {
  const { t } = useLocale();
  const dialog = useRef(null), host = useRef(null), field = useRef(null);
  const codeInput = useRef(null);
  const [group, setGroup] = useState("Cơ bản");
  const [recent, setRecent] = useState(recentFormulas);
  const [latex, setLatex] = useState(initial.latex);
  const [display, setDisplay] = useState(initial.display);
  const [status, setStatus] = useState("");
  const [loading, setLoading] = useState(true);
  const [failed, setFailed] = useState(false);
  const source = singleLineLatex(latex);
  const markdown = formulaMarkdown(source, display);
  const ready = useMemo(() => !!source && !!mathHtml(source, display), [source, display]);
  const palette = useMemo(() => (templates[group] || []).map(item => {
    const [name, code] = typeof item === "string" ? [item, item] : item;
    return { name, code, html: mathHtml(code.replace(/#[0?]/g, "\\square ")) };
  }), [group]);

  useLayoutEffect(() => {
    const modal = dialog.current;
    modal.showModal();
    let disposed = false;
    import("mathlive").then(({ MathfieldElement }) => {
      if (disposed) return;
      // The app already bundles KaTeX fonts for answers. Never fetch from a CDN.
      MathfieldElement.fontsDirectory = null;
      MathfieldElement.soundsDirectory = null;
      const editor = new MathfieldElement();
      field.current = editor;
      editor.mathVirtualKeyboardPolicy = "manual";
      editor.setAttribute("aria-label", t("Soạn trực quan"));
      host.current.append(editor);
      // The user may have started typing before the lazy module finished loading.
      editor.setValue(codeInput.current.value, { silenceNotifications: true });
      editor.addEventListener("input", () => {
        setLatex(editor.getValue());
        setStatus("");
      });
      setLoading(false);
      if (document.activeElement !== codeInput.current) editor.focus();
    }).catch(() => {
      if (!disposed) {
        setFailed(true);
        setLoading(false);
      }
    });
    return () => {
      disposed = true;
      field.current?.remove();
      field.current = null;
      modal.close();
    };
  }, []);

  function update(value) {
    setStatus("");
    setLatex(value);
    field.current?.setValue(value, { silenceNotifications: true });
  }

  function useTemplate(code) {
    const editor = field.current;
    editor.focus();
    editor.insert(code, { format: "latex", selectionMode: "placeholder" });
    setLatex(editor.getValue());
    setStatus("");
  }

  async function copy() {
    try {
      await copyText(markdown);
      setRecent(rememberFormula(source, display));
      setStatus(t("Copied!"));
    } catch {
      setStatus(t("Không copy được"));
    }
  }

  function insert() {
    const input = inputRef.current;
    if (input.maxLength >= 0 && insertFormula(input.value, initial, markdown).text.length > input.maxLength) {
      setStatus(t("Nội dung vượt quá độ dài cho phép."));
      return;
    }
    rememberFormula(source, display);
    finish(markdown);
  }

  return <dialog className="formula-dialog" ref={dialog} aria-label={t("Soạn công thức")}
    onCancel={e => { e.preventDefault(); finish(); }}
    onKeyDown={e => {
      e.stopPropagation();
      if (e.key === "Enter" && e.target === field.current) e.preventDefault();
    }}>
    <header>
      <h2><Sigma size={20} />{t("Soạn công thức")}</h2>
      <button type="button" title={t("Đóng")} aria-label={t("Đóng")} onClick={() => finish()}><X size={17} /></button>
    </header>
    <div className="formula-body">
      <div className="formula-groups">
        {[...Object.keys(templates), "Gần đây"].map(name => <button key={name} type="button"
          aria-pressed={name === group} onClick={() => setGroup(name)}>
          {name === "Gần đây" && <History size={14} />}{t(name)}
        </button>)}
      </div>
      <div className="formula-palette">
        {group === "Gần đây" ? (recent.length ? recent.map(item =>
          <button key={item.latex} type="button" title={item.latex} onClick={() => {
            update(item.latex);
            setDisplay(item.display);
            field.current?.focus();
          }}><span dangerouslySetInnerHTML={{ __html: mathHtml(item.latex) || "" }} /></button>
        ) : <small>{t("Chưa có công thức gần đây.")}</small>) : palette.map(({ name, code, html }) =>
          <button type="button" key={code} disabled={loading || failed} title={t(name)} aria-label={t(name)}
            onMouseDown={e => e.preventDefault()} onClick={() => useTemplate(code)}>
            {html ? <span dangerouslySetInnerHTML={{ __html: html }} /> : t(name)}
          </button>)}
      </div>
      <div className="formula-caption"><strong>{t("Soạn trực quan")}</strong>
        <small>{t("Nhấn Tab để chuyển ô")}</small>
      </div>
      <div className="formula-field" ref={host} />
      {loading && <small>{t("Đang tải…")}</small>}
      {failed && <small role="alert">{t("Không tải được trình soạn trực quan. Bạn vẫn có thể nhập LaTeX.")}</small>}
      <label className="formula-code">LaTeX
        <textarea ref={codeInput} rows={2} spellCheck={false} value={latex} placeholder="\frac{a}{b}"
          onChange={e => update(e.target.value)}
          onPaste={e => {
            const value = e.clipboardData.getData("text/plain").trim();
            const wrapped = value.match(/^(\${1,2})([\s\S]+?)\1$/);
            if (wrapped && e.target.selectionEnd - e.target.selectionStart === latex.length) {
              e.preventDefault();
              update(wrapped[2].trim());
              setDisplay(wrapped[1] === "$$");
            }
          }} />
      </label>
      <div className="formula-caption">
        <div className="formula-placement">
          {[false, true].map(block => <button type="button" key={String(block)} aria-pressed={display === block}
            onClick={() => { setDisplay(block); setStatus(""); }}>{t(block ? "Dòng riêng" : "Trong câu")}</button>)}
        </div>
        <small role="status">{status || (source && !ready ? t("Hãy điền đủ các ô và kiểm tra LaTeX.") : "")}</small>
      </div>
    </div>
    <footer>
      <button type="button" onClick={() => finish()}>{t("Hủy")}</button>
      <button type="button" disabled={!ready} onClick={copy}><Copy size={15} />{t("Sao chép Markdown")}</button>
      <button type="button" className="primary" disabled={!ready || disabled} onClick={insert}>
        <CornerDownLeft size={16} />{t(initial.editing ? "Cập nhật công thức" : "Chèn vào chat")}
      </button>
    </footer>
  </dialog>;
}

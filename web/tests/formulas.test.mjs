import { test } from "node:test";
import assert from "node:assert/strict";
import katex from "katex";
import { templates } from "../src/formulaTemplates.js";
import { formulas, formulaSelection, formulaMarkdown, insertFormula, recentFormulas, rememberFormula } from "../src/formulas.js";

test("only explicit math in text, leaving code, prices and escaped dollars alone", () => {
  const source = "Price $30 or $40, \\$x\\$ and `$code$`\n$$a+b$$ and $x$2";
  assert.deepEqual(formulas(source).map(f => [f.latex, f.display]), [["a+b", true], ["x", false]]);
  assert.deepEqual(formulas("```tex\n$x$\n```"), []);
});

test("edits only the equation containing the caret or selected exactly", () => {
  const draft = "A $x$ B $$y^2$$ C";
  for (const selection of [[12, 12], [8, 15]]) {
    const match = formulaSelection(draft, ...selection);
    assert.equal(match.editing, true);
    assert.equal(match.latex, "y^2");
    assert.equal(match.display, true);
    assert.deepEqual(insertFormula(draft, match, "$z$"), { text: "A $x$ B $z$ C", caret: 11 });
  }
  assert.equal(formulaSelection(draft, 5, 5).editing, false);
  assert.equal(insertFormula(draft, formulaSelection(draft, 5, 5), "$n$").text, "A $x$ $n$ B $$y^2$$ C");
});

test("display math stays on one line for batch creation and keeps matrix row separators", () => {
  assert.equal(formulaMarkdown(" A \n+ B ", false), "$A  + B$");
  assert.equal(formulaMarkdown("a&b\\\\\r\nc&d", true), "$$a&b\\\\ c&d$$");
});

test("all palette templates render in KaTeX with slots and with values", () => {
  for (const item of Object.values(templates).flat()) {
    const code = typeof item === "string" ? item : item[1];
    for (const replacement of ["\\square ", "x"]) {
      katex.renderToString(code.replace(/#[0?]/g, replacement), { trust: false });
    }
  }
});

test("recent equations deduplicate, cap at 30 and tolerate unavailable storage", () => {
  let saved;
  globalThis.localStorage = { getItem: () => saved, setItem: (_, value) => { saved = value; } };
  try {
    for (let i = 0; i < 32; i++) rememberFormula(String(i), false);
    rememberFormula("4", true);
    const list = recentFormulas();
    assert.equal(list.length, 30);
    assert.deepEqual(list[0], { latex: "4", display: true });
    assert.equal(list.at(-1).latex, "2");
    assert.equal(list.filter(item => item.latex === "4").length, 1);
  } finally {
    delete globalThis.localStorage;
  }
  assert.deepEqual(recentFormulas(), []);
  assert.doesNotThrow(() => rememberFormula("x", true));
});

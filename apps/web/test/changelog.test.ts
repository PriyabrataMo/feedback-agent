// The changelog's release-notes reader: GitHub's text becomes plain React text, and only http(s) links survive.
import { expect, test } from "bun:test";
import { createElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { Markdown } from "../src/app/docs/_lib/markdown";

const html = (source: string) =>
  renderToStaticMarkup(createElement(Markdown, { source }));

test("headings, lists, code and bold", () => {
  const out = html(
    "### Features\n\n* **web:** a checklist\n* the `?` key\n\n1. one\n2. two",
  );
  expect(out).toContain("Features</h3>");
  expect(out).toContain("<strong>web:</strong> a checklist");
  expect(out).toContain("<code");
  expect(out).toMatch(/<ul[^>]*>.*<li>.*<\/li>.*<\/ul>/s);
  expect(out).toMatch(/<ol[^>]*>.*two.*<\/ol>/s);
});

test("http(s) links are kept, any other scheme is dropped to its text", () => {
  const out = html(
    "[#42](https://github.com/o/r/pull/42) and [x](javascript:void)",
  );
  expect(out).toContain('href="https://github.com/o/r/pull/42"');
  expect(out).not.toContain("javascript:");
  expect(out).toContain(" and x</p>");
});

test("HTML in the notes is shown as text, never parsed", () => {
  const out = html('<img src=x onerror="alert(1)"> <script>alert(1)</script>');
  expect(out).not.toContain("<img");
  expect(out).not.toContain("<script");
  expect(out).toContain("&lt;script&gt;");
});

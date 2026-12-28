import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import test from "node:test";
import { build } from "vitepress";

function buildSite(t, source) {
  const root = mkdtempSync(join(import.meta.dirname, "../.test-"));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(join(root, ".vitepress"));
  writeFileSync(
    join(root, ".vitepress/config.mts"),
    'export { default } from "../../.vitepress/config.mts";',
  );
  mkdirSync(join(root, "src/topics"), { recursive: true });
  writeFileSync(join(root, "src/index.md"), "# Home\n\n" + source);
  writeFileSync(join(root, "src/topics/index.md"), "# Topics\n");
  writeFileSync(join(root, "src/a.b.md"), "# Dotted\n");
  writeFileSync(join(root, "src/guide.md"), `# Setup

<h2 id="custom">Heading</h2>

<a id="legacy"></a>

::: tip
[Home](/#home)
:::
`);
  return build(root);
}

test("published anchors, external URLs and downloads pass", (t) => buildSite(t, `
[Setup](./guide.md#setup)
[Custom](./guide.md#custom)
[Legacy](./guide.md#legacy)
[Topics](/topics/#topics)
[Open](./a.b#dotted){target="_blank"}
[Save](./guide.html#setup){download}
[External](//example.org:8443/guide.html#missing){target="_blank"}
[External](https://example.org/missing.html#none){download}
[Installer](./app.dmg#package){download}
`));

test("VitePress rejects missing Markdown pages", (t) =>
  assert.rejects(buildSite(t, "[Page](./missing.md)"), /dead link/i));

test("rendered links point to published pages and anchors", async (t) => {
  const source = `
[Before](./guide.md#before)
[Open](./open.html#new-tab){target="_blank"}
[Save](./save.html#offline){download}
[Source](./guide.md#setup){target="_blank"}
[Source](./guide.md#custom){download}

::: tip [Page](./title.md) [Title](./guide.md#title)
[Body](./guide.md#body)
[Open](./a.b#bad){target="_blank"}
[Save](./guide.html#download){download="guide.html"}
[Home](/#unknown)
[Topics](/topics/#missing)
:::
`;
  await assert.rejects(buildSite(t, source), ({ message }) => {
    assert.match(message, /^Broken heading links/);
    for (const link of [
      "./guide.html#before", "./open.html#new-tab", "./save.html#offline",
      "./guide.md#setup", "./guide.md#custom",
      "./title.html", "./guide.html#title", "./guide.html#body",
      "./a.b#bad", "./guide.html#download", "/#unknown", "/topics/#missing",
    ]) {
      assert.ok(message.includes(link), `Expected ${link} in ${message}`);
    }
    return true;
  });
});

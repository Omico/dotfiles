import { globSync, readFileSync } from "node:fs";
import { extname, join } from "node:path";
import { type DefaultTreeAdapterTypes, parse } from "parse5";
import { defineConfig } from "vitepress";
import commandsSidebar from "./commands.sidebar.mts";
import generatedSidebar from "./sidebar.generated.mts";
import generatedNav from "./nav.generated.mts";

function readPage(file: string) {
  const ids = new Set<string>();
  const links: string[] = [];

  function visit(node: DefaultTreeAdapterTypes.ParentNode, inMain = false) {
    for (const child of node.childNodes) {
      if (!("tagName" in child)) continue;
      for (const { name, value } of child.attrs) {
        if (name === "id") ids.add(value);
        if (inMain && child.tagName === "a" && name === "href") links.push(value);
      }
      visit(child, inMain || child.tagName === "main");
    }
  }

  visit(parse(readFileSync(file, "utf8")));
  return { ids, links };
}

export default defineConfig({
  base: "/",
  srcDir: "src",
  title: "Omico's dotfiles",
  description: "Docs for Omico's dotfiles.",
  // VitePress drops fragments from its checks and skips target and download links.
  buildEnd({ outDir }) {
    const files = globSync("**/*.html", { cwd: outDir });
    const pages = new Map(files.map((file) => [file, readPage(join(outDir, file))]));
    const broken = [];
    for (const [page, { links }] of pages) {
      for (const href of links) {
        if (href.startsWith("#") || href.startsWith("//") || URL.canParse(href)) continue;
        const url = new URL(href, `file:///${page}`);
        const path = decodeURI(url.pathname).replace(/\/$/, "/index.html").slice(1);
        const target = pages.get(path) ?? pages.get(`${path}.html`);
        // A dotted page name can look like a download until we check the output.
        if (!target && !["", ".html", ".md"].includes(extname(path))) continue;
        const id = url.hash.slice(1).split(":~:", 1)[0];
        if (!target || (id && !target.ids.has(decodeURIComponent(id)))) {
          broken.push(`${page} -> ${href}`);
        }
      }
    }
    if (broken.length) throw new Error(`Broken heading links\n${broken.join("\n")}`);
  },
  themeConfig: {
    socialLinks: [
      { icon: "github", link: "https://github.com/Omico/dotfiles" },
    ],
    nav: [
      { text: "Home", link: "/" },
      { text: "Commands", link: "/commands/" },
      { text: "Application settings", link: "/app-settings" },
      ...generatedNav,
    ],
    sidebar: {
      ...commandsSidebar,
      ...generatedSidebar,
    },
  },
});

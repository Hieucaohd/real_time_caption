import { build, context } from "esbuild";
import { mkdir, copyFile } from "node:fs/promises";
await mkdir("dist", { recursive: true });
await copyFile("index.html", "dist/index.html");
await mkdir("dist/share", { recursive: true });
await copyFile("share.html", "dist/share/index.html");
const options = {
  entryPoints: ["src/main.jsx"],
  bundle: true,
  outdir: "dist/assets",
  jsx: "automatic",
  minify: !process.argv.includes("--watch"),
  sourcemap: false,
  define: { "process.env.NODE_ENV": '"production"' },
  loader: { ".woff": "file", ".woff2": "file", ".ttf": "file" },
};
const reader = { ...options, entryPoints: ["src/share-reader.jsx"], outdir: "dist/share/assets" };
if (process.argv.includes("--watch")) {
  await Promise.all([options, reader].map(async config => (await context(config)).watch()));
} else {
  await Promise.all([build(options), build(reader)]);
}

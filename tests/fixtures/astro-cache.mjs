import { rename, writeFile } from "node:fs/promises";
import path from "node:path";

// Each temporary project links the same installed packages. Keep its build caches local.
export async function isolateAstroCache(directory) {
  const config = path.join(directory, "astro.config.mjs");
  await rename(config, path.join(directory, "project.config.mjs"));
  await writeFile(config, `import project from "./project.config.mjs";
export default {
  ...project,
  cacheDir: "./.astro-cache",
  vite: { ...project.vite, cacheDir: "./.vite-cache" },
};
`);
}

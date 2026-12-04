import type { APIRoute } from "astro";
import { people } from "../../data/archive";
import { renderArchivePreview } from "../../lib/social-images.mjs";

export function getStaticPaths() {
  return ["home", "brand"].map(kind => ({params: {kind}}));
}

export const GET: APIRoute = async ({params}) => {
  const png = await renderArchivePreview(params.kind, people);
  return new Response(new Uint8Array(png), {headers: {"Content-Type": "image/png"}});
};

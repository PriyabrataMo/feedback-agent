import { notFound } from "next/navigation";
import { post, POSTS } from "@/content/blog";
import { renderCardOgImage } from "@/lib/og/render";

export function generateStaticParams() {
  return POSTS.map((p) => ({ slug: p.slug }));
}

/** The post's Open Graph image, at a fixed address that its metadata and JSON-LD both name. */
export async function GET(
  _: Request,
  { params }: RouteContext<"/blog/[slug]/og.png">,
) {
  const p = post((await params).slug);
  if (!p) notFound();
  return renderCardOgImage("Blog", p.title);
}

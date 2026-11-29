import { notFound } from "next/navigation";
import { comparison, COMPARISONS } from "@/content/compare";
import { renderCardOgImage } from "@/lib/og/render";

export function generateStaticParams() {
  return COMPARISONS.map((c) => ({ slug: c.slug }));
}

export async function GET(
  _: Request,
  { params }: RouteContext<"/compare/[slug]/og.png">,
) {
  const c = comparison((await params).slug);
  if (!c) notFound();
  return renderCardOgImage("Compare", `Showbug vs ${c.name}`);
}

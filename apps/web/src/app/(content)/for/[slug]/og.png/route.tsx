import { notFound } from "next/navigation";
import { findUseCase, USE_CASES } from "@/content/use-cases";
import { renderCardOgImage } from "@/lib/og/render";

export function generateStaticParams() {
  return USE_CASES.map((u) => ({ slug: u.slug }));
}

export async function GET(
  _: Request,
  { params }: RouteContext<"/for/[slug]/og.png">,
) {
  const u = findUseCase((await params).slug);
  if (!u) notFound();
  return renderCardOgImage("Use case", u.h1);
}

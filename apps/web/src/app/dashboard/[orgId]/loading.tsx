import { PageSkeleton } from "@/components/app/bits";

/** Any page of an organisation, before its own skeleton is ready: shown at once on a click. */
export default function Loading() {
  return <PageSkeleton />;
}

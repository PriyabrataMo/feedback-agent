"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  useEffect,
  useId,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import { Search } from "lucide-react";
import { useHydrated } from "@/components/app/until-hydrated";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { DOC_PAGES, docPage } from "../_lib/pages";
import {
  highlight,
  search,
  termsOf,
  type Hit,
  type SearchPage,
} from "../_lib/search";

/** What the search knows before the full index arrives, or when it cannot: each page's title and summary. */
const TITLES: SearchPage[] = DOC_PAGES.map(
  ({ href, title, description }) => ({ href, title, description, sections: [] }),
);

/** Where most readers go first, shown before anything is typed. */
const SUGGESTED: Hit[] = [
  "/docs/quick-start",
  "/docs/install",
  "/docs/integrations",
  "/docs/rest-api",
  "/docs/cli",
  "/docs/troubleshooting",
].map((href) => {
  const { title, description } = docPage(href);
  return { href, page: title, section: null, excerpt: description };
});

const noSubscription = () => () => {};
const onMac = () => /Mac|iPhone|iPad/.test(navigator.userAgent);

/** The search box in the docs header: opens on a click, Ctrl or Cmd K, or `/`, and finds text on every page. */
export function DocSearch() {
  const router = useRouter();
  const hydrated = useHydrated();
  const mac = useSyncExternalStore(noSubscription, onMac, () => false);
  const id = useId();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0);
  const [index, setIndex] = useState<SearchPage[]>(TITLES);
  const asked = useRef(false);

  // The full text is fetched the first time the box opens; until it arrives, titles still answer.
  useEffect(() => {
    if (!open || asked.current) return;
    asked.current = true;
    fetch("/docs/search-index")
      .then((response) => (response.ok ? response.json() : Promise.reject()))
      .then((data: { pages: SearchPage[] }) => setIndex(data.pages))
      .catch(() => {
        asked.current = false; // ask again next time it opens
      });
  }, [open]);

  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      const target = event.target;
      const typing =
        target instanceof HTMLElement &&
        (target.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName));
      const chord = (event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k";
      const slash =
        event.key === "/" && !typing && !event.metaKey && !event.ctrlKey && !event.altKey;
      if (!chord && !slash) return;
      event.preventDefault();
      setOpen(true);
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const terms = useMemo(() => termsOf(query), [query]);
  const hits = useMemo(
    () => (terms.length ? search(index, query) : SUGGESTED),
    [index, query, terms.length],
  );
  const optionId = (i: number) => `${id}-option-${i}`;

  useEffect(() => {
    document.getElementById(`${id}-option-${active}`)?.scrollIntoView({ block: "nearest" });
  }, [active, id]);

  function close(next: boolean) {
    setOpen(next);
    if (!next) {
      setQuery("");
      setActive(0);
    }
  }

  function onKeyDown(event: React.KeyboardEvent) {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      setActive((i) => Math.min(i + 1, hits.length - 1));
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      setActive((i) => Math.max(i - 1, 0));
    } else if (event.key === "Enter" && hits[active]) {
      event.preventDefault();
      close(false);
      router.push(hits[active].href);
    }
  }

  return (
    <>
      <Button
        type="button"
        variant="outline"
        size="sm"
        disabled={!hydrated}
        onClick={() => setOpen(true)}
        aria-label="Search docs"
        aria-keyshortcuts="Control+K Meta+K"
        className="gap-2 text-muted-foreground md:w-56 md:justify-start"
      >
        <Search aria-hidden="true" />
        <span className="hidden md:inline">Search docs</span>
        <kbd className="ml-auto hidden rounded border border-border px-1.5 font-sans text-xs md:inline">
          {mac ? "⌘K" : "Ctrl K"}
        </kbd>
      </Button>

      <Dialog open={open} onOpenChange={close}>
        <DialogContent
          showCloseButton={false}
          className="top-20 translate-y-0 gap-3 p-3 sm:max-w-xl"
        >
          <DialogTitle className="sr-only">Search the docs</DialogTitle>
          <DialogDescription className="sr-only">
            Type to search every docs page. Use the arrow keys to choose a
            result and Enter to open it.
          </DialogDescription>
          <Input
            role="combobox"
            aria-expanded="true"
            aria-controls={`${id}-results`}
            aria-activedescendant={hits.length ? optionId(active) : undefined}
            aria-label="Search the docs"
            autoComplete="off"
            spellCheck={false}
            placeholder="Search the docs"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setActive(0);
            }}
            onKeyDown={onKeyDown}
          />
          {!terms.length && (
            <p className="px-1 text-xs font-semibold tracking-wide text-muted-foreground uppercase">
              Suggested
            </p>
          )}
          <ul
            id={`${id}-results`}
            role="listbox"
            aria-label="Results"
            className="max-h-[60vh] space-y-0.5 overflow-y-auto"
          >
            {hits.map((hit, i) => (
              <li key={hit.href} role="presentation">
                <Link
                  role="option"
                  id={optionId(i)}
                  aria-selected={i === active}
                  href={hit.href}
                  onClick={() => close(false)}
                  onMouseMove={() => setActive(i)}
                  className={`block rounded-md px-3 py-2 outline-none ${i === active ? "bg-muted" : ""}`}
                >
                  <span className="block text-sm">
                    <span className="text-muted-foreground">{hit.page}</span>
                    {hit.section && (
                      <>
                        <span aria-hidden="true" className="text-muted-foreground">
                          {" › "}
                        </span>
                        <span className="font-semibold">{hit.section}</span>
                      </>
                    )}
                  </span>
                  <span className="mt-0.5 line-clamp-2 block text-sm text-muted-foreground">
                    {highlight(hit.excerpt, terms).map((piece, j) =>
                      piece.match ? (
                        <mark key={j} className="rounded-sm bg-primary/15 text-foreground">
                          {piece.text}
                        </mark>
                      ) : (
                        piece.text
                      ),
                    )}
                  </span>
                </Link>
              </li>
            ))}
          </ul>
          {terms.length > 0 && !hits.length && (
            <p className="px-3 py-4 text-sm text-muted-foreground">
              Nothing matches “{query.trim()}”. Try fewer or different words.
            </p>
          )}
          <p aria-live="polite" className="sr-only">
            {terms.length
              ? `${hits.length} ${hits.length === 1 ? "result" : "results"}`
              : ""}
          </p>
        </DialogContent>
      </Dialog>
    </>
  );
}

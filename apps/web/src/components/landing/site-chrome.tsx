import Link from "next/link";
import { ThemeToggle } from "@/components/landing/theme-toggle";
import { COMPARISONS } from "@/content/compare";
import { USE_CASES } from "@/content/use-cases";

export function Mark({ className }: { className?: string }) {
  return (
    <svg
      viewBox="0 0 32 32"
      aria-hidden="true"
      className={className}
      fill="none"
    >
      <path
        d="M5 11V5h6M21 5h6v6M27 21v6h-6M11 27H5v-6"
        stroke="var(--sb-mark)"
        strokeWidth="2.6"
        strokeLinecap="square"
      />
      <circle cx="16" cy="16" r="4.4" fill="var(--sb-rec)" />
    </svg>
  );
}

export type NavItem = { href: string; label: string };

// In-page anchors stay plain links, so the landing's sections scroll as they always have.
function NavLink({ href, label, className }: NavItem & { className: string }) {
  return href.startsWith("#") ? (
    <a className={className} href={href}>
      {label}
    </a>
  ) : (
    <Link className={className} href={href}>
      {label}
    </Link>
  );
}

const CONTENT_NAV: NavItem[] = [
  { href: "/#how-it-works", label: "How it works" },
  { href: "/blog", label: "Blog" },
  { href: "/compare", label: "Compare" },
  { href: "/docs", label: "Docs" },
];

/** The marketing header. The landing passes its own in-page sections; content pages use the default. */
export function SiteHeader({
  nav = CONTENT_NAV,
  waitlistHref = "/#waitlist",
}: {
  nav?: NavItem[];
  waitlistHref?: string;
}) {
  return (
    <header className="sticky top-0 z-40 border-b border-sb-line/80 bg-sb-paper/90 backdrop-blur-md">
      <div className="mx-auto flex max-w-7xl items-center justify-between px-5 py-4 sm:px-8">
        <Link
          href="/"
          aria-label="Showbug home"
          className="flex items-center gap-2 rounded-md font-display text-xl font-bold tracking-tight outline-none focus-visible:ring-3 focus-visible:ring-sb-focus/60"
        >
          <Mark className="size-7" />
          Showbug
        </Link>
        <nav
          aria-label="Main navigation"
          className="hidden items-center gap-7 md:flex"
        >
          {nav.map((item) => (
            <NavLink key={item.href} {...item} className="sb-nav-link" />
          ))}
        </nav>
        <div className="flex items-center gap-2 sm:gap-3">
          <Link
            href="/login"
            className="sb-nav-link px-2 py-2.5 text-sm font-semibold"
          >
            Sign in
          </Link>
          <a
            href={waitlistHref}
            className="hidden rounded-lg bg-sb-ink px-4 py-2.5 text-sm font-semibold text-sb-paper outline-none transition-transform hover:-translate-y-0.5 focus-visible:ring-3 focus-visible:ring-sb-focus/60 min-[420px]:inline-flex"
          >
            Join the waitlist
          </a>
          <ThemeToggle />
        </div>
      </div>
    </header>
  );
}

const FOOTER_COLUMNS: { title: string; links: NavItem[] }[] = [
  {
    title: "Product",
    links: [
      { href: "/#how-it-works", label: "How it works" },
      { href: "/#integrations", label: "Integrations" },
      { href: "/#questions", label: "Questions" },
      { href: "/#waitlist", label: "Join the waitlist" },
      { href: "/login", label: "Sign in" },
    ],
  },
  {
    title: "Resources",
    links: [
      { href: "/docs", label: "Docs" },
      { href: "/docs/install", label: "Install guide" },
      { href: "/docs/privacy", label: "Privacy and masking" },
      { href: "/blog", label: "Blog" },
    ],
  },
  {
    title: "Use cases",
    links: USE_CASES.map((u) => ({ href: `/for/${u.slug}`, label: u.nav })),
  },
  {
    title: "Compare",
    links: [
      ...COMPARISONS.map((c) => ({
        href: `/compare/${c.slug}`,
        label: `Showbug vs ${c.name}`,
      })),
      { href: "/compare", label: "All comparisons" },
    ],
  },
];

export function SiteFooter() {
  return (
    <footer className="border-t border-sb-line bg-sb-paper text-sb-soft">
      <nav
        aria-label="Footer navigation"
        className="mx-auto grid max-w-7xl grid-cols-2 gap-8 px-5 py-12 text-sm sm:px-8 md:grid-cols-4"
      >
        {FOOTER_COLUMNS.map((col) => (
          <div key={col.title}>
            <h2 className="sb-kicker">{col.title}</h2>
            <ul className="mt-4 space-y-2.5">
              {col.links.map((link) => (
                <li key={link.href}>
                  <NavLink
                    {...link}
                    className="rounded-sm outline-none hover:text-sb-ink focus-visible:ring-3 focus-visible:ring-sb-focus/60"
                  />
                </li>
              ))}
            </ul>
          </div>
        ))}
      </nav>
      <div className="mx-auto flex max-w-7xl flex-col gap-3 border-t border-sb-line px-5 py-6 text-sm sm:flex-row sm:items-center sm:justify-between sm:px-8">
        <p className="flex items-center gap-2 text-sb-ink">
          <Mark className="size-5" />
          Showbug · showbugai.com
        </p>
        <p>Pre-launch · details may change</p>
      </div>
    </footer>
  );
}

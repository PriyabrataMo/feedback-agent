import { readFile } from "node:fs/promises";
import { join } from "node:path";
import { ImageResponse } from "next/og";

export const OG_SIZE = { width: 1200, height: 630 };
export const OG_ALT =
  "Showbug, a voice bug reporting widget: customers talk, your team gets the full bug report";

const fontDir = join(process.cwd(), "src/lib/og");
const display = readFile(join(fontDir, "bricolage-800.ttf"));
const body = readFile(join(fontDir, "geist-500.ttf"));

/** Shared by opengraph-image and twitter-image so link previews match everywhere. */
export async function renderOgImage() {
  const [displayFont, bodyFont] = await Promise.all([display, body]);
  return new ImageResponse(
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        background: "#11162b",
        color: "#eceffa",
        padding: "64px 72px",
        fontFamily: "Geist",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 18 }}>
        <svg width="56" height="56" viewBox="0 0 32 32" fill="none">
          <path
            d="M5 11V5h6M21 5h6v6M27 21v6h-6M11 27H5v-6"
            stroke="#ffa63d"
            strokeWidth="2.6"
            strokeLinecap="square"
          />
          <circle cx="16" cy="16" r="4.4" fill="#ff5a64" />
        </svg>
        <div
          style={{
            fontFamily: "Bricolage",
            fontSize: 44,
            fontWeight: 800,
            letterSpacing: -1,
          }}
        >
          Showbug
        </div>
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 28 }}>
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            fontFamily: "Bricolage",
            fontSize: 124,
            fontWeight: 800,
            lineHeight: 1.02,
            letterSpacing: -4,
          }}
        >
          <div style={{ display: "flex", marginRight: 28 }}>Voice bug</div>
          <div
            style={{
              display: "flex",
              background: "rgba(255,166,61,0.3)",
              border: "5px solid #ffa63d",
              padding: "0 18px",
            }}
          >
            reports.
          </div>
        </div>
        <div style={{ fontSize: 38, color: "#a6aecb", maxWidth: 880 }}>
          Customers talk. Your team gets the replay, video, transcript and logs.
        </div>
      </div>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontSize: 28,
          color: "#a6aecb",
        }}
      >
        <div>showbugai.com</div>
        <div style={{ color: "#ffa63d" }}>Join the waitlist</div>
      </div>
    </div>,
    {
      ...OG_SIZE,
      fonts: [
        { name: "Bricolage", data: displayFont, weight: 800, style: "normal" },
        { name: "Geist", data: bodyFont, weight: 500, style: "normal" },
      ],
    },
  );
}

/** A title card for blog posts, comparisons and use cases: the same palette and logo as the site image. */
export async function renderCardOgImage(kicker: string, title: string) {
  const [displayFont, bodyFont] = await Promise.all([display, body]);
  return new ImageResponse(
    <div
      style={{
        width: "100%",
        height: "100%",
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        background: "#11162b",
        color: "#eceffa",
        padding: "64px 72px",
        fontFamily: "Geist",
      }}
    >
      <div style={{ display: "flex", alignItems: "center", gap: 16 }}>
        <svg width="48" height="48" viewBox="0 0 32 32" fill="none">
          <path
            d="M5 11V5h6M21 5h6v6M27 21v6h-6M11 27H5v-6"
            stroke="#ffa63d"
            strokeWidth="2.6"
            strokeLinecap="square"
          />
          <circle cx="16" cy="16" r="4.4" fill="#ff5a64" />
        </svg>
        <div style={{ fontFamily: "Bricolage", fontSize: 38, fontWeight: 800 }}>
          Showbug
        </div>
        <div
          style={{
            marginLeft: 12,
            border: "3px solid #ffa63d",
            color: "#ffa63d",
            padding: "4px 16px",
            fontSize: 26,
          }}
        >
          {kicker}
        </div>
      </div>
      <div
        style={{
          display: "flex",
          fontFamily: "Bricolage",
          fontSize: title.length > 70 ? 64 : 78,
          fontWeight: 800,
          lineHeight: 1.08,
          letterSpacing: -2,
        }}
      >
        {title}
      </div>
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          fontSize: 28,
          color: "#a6aecb",
        }}
      >
        <div>showbugai.com</div>
        <div style={{ color: "#ffa63d" }}>Voice bug reports for SaaS</div>
      </div>
    </div>,
    {
      ...OG_SIZE,
      fonts: [
        { name: "Bricolage", data: displayFont, weight: 800, style: "normal" },
        { name: "Geist", data: bodyFont, weight: 500, style: "normal" },
      ],
    },
  );
}

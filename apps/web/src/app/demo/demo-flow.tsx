"use client";

import {
  type RefObject,
  useCallback,
  useEffect,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";
import {
  CONSENT_POINTS,
  type DemoReport,
  type PollOutcome,
  canRecord,
  issueMessage,
  pollReport,
  readyToRecord,
  reportFetcher,
} from "./_lib/demo";

export type DemoConfig = {
  publicKey: string;
  apiUrl: string;
  /** Cloudflare Turnstile's site key (TURNSTILE_SITE_KEY): the check runs only when it is set. */
  turnstileSiteKey?: string;
  /** The launch video shown when the demo is busy (DEMO_VIDEO_URL). */
  videoUrl?: string;
  /** The public repository the reports are filed in (DEMO_REPO_URL). */
  repoUrl?: string;
};

type Started = { sessionId: string; viewToken: string };
type DemoEvent =
  | ({ type: "started" } & Started)
  | { type: "done" | "error" }
  | { type: "refused"; status?: number; code?: string };

type Turnstile = {
  render: (el: HTMLElement, opts: Record<string, unknown>) => string;
  reset: (id: string) => void;
};

const LOADER_ID = "showbug-loader";
const noop = () => () => {};

/** The guide, the consent gate and the payoff page around the sample app. */
export function DemoFlow(config: DemoConfig) {
  // The server cannot know the browser: undefined until hydrated.
  const supported = useSyncExternalStore(
    noop,
    () => canRecord(navigator),
    () => undefined,
  );
  const [busy, setBusy] = useState(false);
  const [accepted, setAccepted] = useState(false);
  const [challenge, setChallenge] = useState<string | null>(null);
  const [started, setStarted] = useState<Started | null>(null);
  const [ended, setEnded] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const resetChallenge = useTurnstile(
    box,
    supported === true && !busy ? config.turnstileSiteKey : undefined,
    setChallenge,
  );
  const ready = readyToRecord({
    accepted,
    challengeRequired: !!config.turnstileSiteKey,
    challengeToken: challenge,
  });

  // Is there room today? A busy demo offers the video before anyone records.
  useEffect(() => {
    if (supported !== true) return;
    void fetch(`${config.apiUrl}/api/v1/demo/status`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-Public-Key": config.publicKey,
      },
      body: "{}",
    })
      .then((r) => (r.ok ? r.json() : null))
      .then((s: { busy?: boolean } | null) => s?.busy && setBusy(true))
      .catch(() => {});
  }, [supported, config.apiUrl, config.publicKey]);

  // The widget's own events: the session's id and token, its end, a refusal.
  useEffect(() => {
    const listen = (e: Event) => {
      const event = (e as CustomEvent<DemoEvent>).detail;
      if (event.type === "started") {
        setStarted({ sessionId: event.sessionId, viewToken: event.viewToken });
        setEnded(false);
        resetChallenge(); // a token is good once: the next report needs another
      } else if (event.type === "done") setEnded(true);
      else if (event.type === "refused") {
        if (event.code === "demo_busy") setBusy(true);
        resetChallenge();
      }
    };
    window.addEventListener("showbug:demo", listen);
    return () => window.removeEventListener("showbug:demo", listen);
  }, [resetChallenge]);

  // The widget appears only after consent, and once: the loader keeps its button for the life of the page.
  useEffect(() => {
    if (!ready || busy || document.getElementById(LOADER_ID)) return;
    const script = document.createElement("script");
    script.id = LOADER_ID;
    script.src = "/sdk/loader.js";
    script.dataset.key = config.publicKey;
    script.dataset.api = config.apiUrl;
    script.dataset.demo = "";
    script.dataset.label = "Report a problem";
    document.body.append(script);
  }, [ready, busy, config.publicKey, config.apiUrl]);
  // The loader reads the Turnstile token as the session starts.
  useEffect(() => {
    const script = document.getElementById(LOADER_ID);
    if (script) script.dataset.challenge = challenge ?? "";
  }, [challenge, ready]);

  if (started && ended)
    return <Payoff config={config} started={started} key={started.sessionId} />;

  return (
    <section
      aria-labelledby="demo-guide"
      className="rounded-xl border border-border bg-card p-5 text-card-foreground shadow-sm"
    >
      <h2 id="demo-guide" className="text-lg font-semibold">
        Try it: report a bug out loud
      </h2>
      <ol className="mt-3 list-decimal space-y-1 pl-5 text-sm">
        <li>
          Click <strong>Pay invoice</strong> in the app below.
        </li>
        <li>
          Click <strong>Report a problem</strong> (bottom right).
        </li>
        <li>Say what went wrong. A voice assistant asks a few questions.</li>
      </ol>
      <p className="mt-2 text-sm text-muted-foreground">
        Reports are at most 90 seconds. When you&apos;re done you&apos;ll see
        the report your team would get.
      </p>

      {supported === false && (
        <p role="status" className="mt-4 rounded-lg bg-muted p-3 text-sm">
          This demo needs <strong>desktop Chrome</strong>: it records a browser
          tab and your microphone, which other browsers don&apos;t support well
          enough yet. You can still look around the sample app.
        </p>
      )}

      {supported === true && busy && (
        <div role="status" className="mt-4 rounded-lg bg-muted p-3 text-sm">
          <p className="font-medium">The demo is busy right now.</p>
          {config.videoUrl ? (
            <p className="mt-1">
              Here&apos;s a{" "}
              <a
                href={config.videoUrl}
                className="font-medium underline underline-offset-4"
              >
                40-second video of a report instead
              </a>
              . Try the live demo again tomorrow.
            </p>
          ) : (
            <p className="mt-1">Please try again tomorrow.</p>
          )}
        </div>
      )}

      {supported === true && !busy && (
        <div className="mt-4 rounded-lg border border-border p-4">
          <h3 className="text-sm font-semibold">Before you record</h3>
          <ul className="mt-2 list-disc space-y-1 pl-5 text-sm">
            {CONSENT_POINTS.map((point) => (
              <li key={point}>{point}</li>
            ))}
          </ul>
          <label className="mt-3 flex items-start gap-2 text-sm font-medium">
            <input
              type="checkbox"
              className="mt-0.5 size-4"
              checked={accepted}
              onChange={(e) => setAccepted(e.target.checked)}
            />
            I understand. Show me the Report a problem button.
          </label>
          {config.turnstileSiteKey && (
            <div ref={box} className="mt-3 min-h-[65px]" />
          )}
          {ready && (
            <p role="status" className="mt-2 text-sm text-muted-foreground">
              The Report a problem button is ready, bottom right.
            </p>
          )}
        </div>
      )}
    </section>
  );
}

/** Cloudflare Turnstile in `box`, loaded only when a site key is set. Returns a reset that asks for a fresh token. */
function useTurnstile(
  box: RefObject<HTMLDivElement | null>,
  siteKey: string | undefined,
  onToken: (token: string | null) => void,
) {
  const widget = useRef<string | null>(null);
  useEffect(() => {
    const el = box.current;
    if (!siteKey || !el) return;
    const render = () => {
      const ts = (window as { turnstile?: Turnstile }).turnstile;
      if (!ts || widget.current) return;
      widget.current = ts.render(el, {
        sitekey: siteKey,
        callback: (token: string) => onToken(token),
        "expired-callback": () => onToken(null),
        "error-callback": () => onToken(null),
      });
    };
    if ((window as { turnstile?: Turnstile }).turnstile) {
      render();
      return;
    }
    const script = document.createElement("script");
    script.src =
      "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
    script.async = true;
    script.onload = render;
    document.head.append(script);
  }, [box, siteKey, onToken]);
  return useCallback(() => {
    const ts = (window as { turnstile?: Turnstile }).turnstile;
    if (ts && widget.current) {
      onToken(null);
      ts.reset(widget.current);
    }
  }, [onToken]);
}

/** The visitor's report, as the API shows it to them, filled in as it is written and filed. */
function Payoff({ config, started }: { config: DemoConfig; started: Started }) {
  const [report, setReport] = useState<DemoReport | null>(null);
  const [outcome, setOutcome] = useState<PollOutcome | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    heading.current?.focus();
    const stop = new AbortController();
    void pollReport(
      reportFetcher({
        apiUrl: config.apiUrl,
        publicKey: config.publicKey,
        ...started,
      }),
      setReport,
      { signal: stop.signal },
    ).then((o) => !stop.signal.aborted && setOutcome(o));
    return () => stop.abort();
  }, [config.apiUrl, config.publicKey, started]);

  const issue = report?.issue;
  return (
    <section
      aria-labelledby="demo-report"
      className="rounded-xl border border-border bg-card p-5 text-card-foreground shadow-sm"
    >
      <h2
        id="demo-report"
        ref={heading}
        tabIndex={-1}
        className="text-lg font-semibold outline-none"
      >
        Your report
      </h2>
      {outcome === "gone" ? (
        <p className="mt-2 text-sm">
          This report is no longer available. Demo reports are deleted within a
          day.
        </p>
      ) : (
        <>
          <p role="status" className="mt-2 text-sm">
            {issueMessage(report, outcome === "slow")}{" "}
            {issue?.status === "created" && issue.url && (
              <a
                href={issue.url}
                className="font-medium underline underline-offset-4"
              >
                Open the issue on GitHub
              </a>
            )}
            {outcome === "slow" && config.repoUrl && (
              <a
                href={config.repoUrl}
                className="font-medium underline underline-offset-4"
              >
                Open the demo repository
              </a>
            )}
          </p>
          {!report?.summary && outcome === null && (
            <p className="mt-2 text-sm text-muted-foreground">
              Writing the summary…
            </p>
          )}
          {report?.summary && (
            <div className="mt-4 space-y-4 text-sm">
              {report.title && (
                <p className="text-base font-semibold">{report.title}</p>
              )}
              <Part title="Summary">
                <p>{report.summary}</p>
              </Part>
              {report.reproSteps.length > 0 && (
                <Part title="Steps to reproduce">
                  <ol className="list-decimal space-y-1 pl-5">
                    {report.reproSteps.map((step, i) => (
                      <li key={i}>{step}</li>
                    ))}
                  </ol>
                </Part>
              )}
            </div>
          )}
          {report && (
            <div className="mt-4 space-y-4 text-sm">
              {report.consoleErrors.length > 0 && (
                <Part title="Console errors">
                  <pre className="overflow-x-auto rounded-md bg-muted p-3 text-xs">
                    {report.consoleErrors
                      .map((e) => `[${e.level}] ${e.message}`)
                      .join("\n")}
                  </pre>
                </Part>
              )}
              {report.failedRequests.length > 0 && (
                <Part title="Failed requests">
                  <pre className="overflow-x-auto rounded-md bg-muted p-3 text-xs">
                    {report.failedRequests
                      .map(
                        (r) =>
                          `${r.method} ${r.url} -> ${r.status || "network error"}`,
                      )
                      .join("\n")}
                  </pre>
                </Part>
              )}
              {report.transcript.length > 0 && (
                <Part title="Transcript">
                  <ul aria-label="Transcript" className="space-y-1">
                    {report.transcript.map((t, i) => (
                      <li key={i}>
                        <span className="font-medium">
                          {t.role === "agent" ? "Assistant" : "You"}:
                        </span>{" "}
                        {t.text}
                      </li>
                    ))}
                  </ul>
                </Part>
              )}
              <p className="text-xs text-muted-foreground">
                Your team would also get the screen recording and a replay of
                the page. They aren&apos;t shown here or published.
              </p>
            </div>
          )}
        </>
      )}
    </section>
  );
}

function Part({
  title,
  children,
}: {
  title: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <h3 className="mb-1 font-semibold">{title}</h3>
      {children}
    </div>
  );
}

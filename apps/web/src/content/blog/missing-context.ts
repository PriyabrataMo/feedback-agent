import type { Post } from "./types";

export const missingContext: Post = {
  slug: "customer-bug-reports-missing-context",
  title:
    "Why customer bug reports say “it doesn’t work”, and how to get the missing context",
  description:
    "What engineers need from a bug report, why customers leave it out, what the follow-up costs, and which questions to ask in the moment instead.",
  published: "2026-11-29",
  updated: "2026-11-29",
  keywords: [
    "how to get better bug reports from customers",
    "steps to reproduce",
    "customer bug reports",
    "bug report template",
  ],
  body: `
A customer writes in: “Export doesn’t work.” Support forwards it to engineering. An engineer opens the app, clicks Export, gets a file, and replies “works for me, can you send more details?” Two days later the customer answers with a screenshot of a blank page. Nobody knows which page.

None of the people in that thread did anything wrong. The customer told you the truth as they saw it. Support passed it on quickly. The engineer tried to reproduce it. The report was simply missing the parts that make a bug fixable, and every hop added delay without adding information.

This post is about those missing parts: what they are, why customers leave them out, what the gap costs, and how to collect them while the customer is still looking at the problem.

## What an engineer needs from a bug report

Most good bug report templates converge on the same five things. They are worth naming, because “more detail” is not something a customer can act on.

1. **What they were trying to do.** The goal, not the click. “I was exporting last month’s invoices for my accountant” tells you the data set, the date range and the urgency.
2. **What they expected to happen.** A CSV download? A confirmation email? A new tab? Many “bugs” are a mismatch between expectation and design, and you can only spot that if the expectation is written down.
3. **What actually happened.** The visible symptom: nothing, a spinner that never ends, an error message (the exact words), the wrong data.
4. **The steps that led there.** Which page, which filters, which record. Bugs that only show up with a specific record or a specific sequence are the ones that “work for me”.
5. **The environment and evidence.** Browser, account, page address, the time it happened, and ideally a recording, the console errors and the failed requests from that moment.

The first three come from the customer’s head. The last two mostly come from the browser. A good process gets each from the place where it actually lives.

## Why customers leave it out

It is tempting to blame the reporter. It is more useful to notice that the gaps are predictable.

- **They describe the symptom, because that is what they experienced.** “It doesn’t work” is an accurate summary from the outside. The cause is invisible to them, so they don’t know which details matter.
- **They don’t know what is unusual about their case.** The customer whose export fails might be the only one with an invoice that has no line items. They have no way to know that is the interesting part.
- **Writing is expensive in the moment.** They are in the middle of a task. A long form with ten fields feels like homework, so they write the shortest true sentence and go back to work.
- **Technical evidence is out of reach.** Asking a customer to open developer tools and copy the console is asking them to learn a new tool to help you. Most won’t, and you shouldn’t need them to.
- **Memory decays fast.** By the time someone asks “what did you click just before?”, the customer has moved on. The exact sequence is often gone within minutes, not days.

## What the follow-up actually costs

The cost of a vague report is not the report. It is everything that happens after it.

- **Round-trips.** Each clarifying question is a message, a wait and a context switch for the customer, support and engineering. A bug that needs three rounds of questions can sit for a week before anyone starts debugging.
- **Lost state.** The page the customer was on, the record they were editing, the error in the console: by the second round-trip, these are usually gone. You end up debugging from a reconstruction.
- **Silent drop-off.** Some customers never answer the follow-up. The bug stays open as “cannot reproduce”, and the customer concludes that reporting problems is pointless.
- **Guessing.** When the details don’t arrive, engineers guess. Sometimes they fix the wrong thing, which costs another cycle and some trust.

A useful mental model: every question you ask after the report is more expensive than the same question asked during it. That makes the reporting moment the best place to invest.

## Ask in the moment: questions that work

If you can ask questions while the customer is still on the page, short and specific questions do far better than a form. The goal is to fill the five gaps above with as little effort from the customer as possible.

### Start open, then narrow

Open with “What were you trying to do?” rather than “Describe the bug.” People answer goals easily. Then narrow down:

- “What did you expect to see after clicking Export?”
- “What happened instead? Was there a message, and what did it say?”
- “Does it happen every time, or only sometimes?”
- “Does it happen with other invoices, or just this one?”
- “What did you do just before? Did you change a filter or a setting?”

### Ask about frequency and scope

“Every time” and “once” are different bugs. So are “every invoice” and “this invoice”. Frequency and scope questions are cheap to answer and save hours of reproduction.

### Confirm in their words

Reading back a one-line summary (“So export gives you nothing for invoices without line items, every time?”) catches misunderstandings while the customer can still correct them. It also tells the customer they were heard, which matters more than it sounds.

### Stop when you have enough

Five questions is usually plenty. The aim is a report an engineer can act on, not a deposition. If the customer doesn’t know an answer, “not sure” is a fine answer to record.

## Collect the technical half automatically

Customers should not have to tell you their browser version, the page address or what the console said. Capture those from the page:

- **Page address and browser.** Trivial to capture and frequently missing from hand-written reports.
- **Console errors from the moment of the problem.** An uncaught exception next to the customer’s description often points straight at the cause.
- **Failed network requests.** Method, address, status and timing. A 500 on the export endpoint turns a mystery into a server log search.
- **Recent clicks and page changes.** The last few actions are usually the steps to reproduce, or close to them.
- **A recording or a replay.** Seeing the screen settles “which page” and “which button” instantly. (We compare the two approaches in [Screen recording vs. session replay](/blog/screen-recording-vs-session-replay).)

Be deliberate about privacy here. Request metadata is useful; request headers and bodies usually contain credentials and personal data and are rarely needed. Form inputs should be masked by default. Our [privacy checklist for bug reporting widgets](/blog/bug-reporting-widget-privacy-checklist) covers the details.

## Where voice helps, and where it doesn’t

Speaking is faster than typing for most people, and a conversation naturally carries follow-up questions. That is why support calls often produce better bug descriptions than tickets do. A customer who talks through the problem while sharing their screen tends to mention the goal, the expectation and the “weird” detail without being prompted.

Voice is not a universal answer, though:

- **Some people won’t talk.** Open-plan offices, shared spaces and plain preference all get in the way. A typed alternative should exist.
- **Audio is sensitive.** Anything said is recorded. Customers need to know that before they start, and you need to handle the recording as personal data.
- **Speech is not evidence.** What the customer remembers and what happened can differ. The recording, the console and the network log are what settle it, so voice should sit next to them, not replace them.
- **Summaries can be wrong.** If software turns a conversation into steps to reproduce, treat those steps as a draft. Check them against the recording before you rely on them.

## A checklist for your own process

Whatever tools you use, you can apply this today:

1. Replace “describe the bug” with “what were you trying to do?” in your report form or support macro.
2. Add explicit “expected” and “actual” prompts, even if they are optional.
3. Ask about frequency and scope in the first reply, not the third.
4. Capture the page address, browser and time automatically.
5. Attach console errors and failed requests from the session where the problem happened, with headers and bodies left out.
6. Read back a one-line summary before closing the conversation.
7. Track how many reports need a follow-up question at all. That number is the clearest signal of whether your reporting process works.

## How Showbug approaches it

Showbug is our attempt at collecting both halves in the reporting moment. Customers click Report a problem inside your app, share the tab and the microphone, and explain what went wrong. A voice agent that sees the screen asks the follow-up questions above, and the report arrives with the recording, a page replay, the transcript, console messages and request metadata, plus a written summary and suggested steps. It is pre-launch and currently works in desktop Chrome. You can read [how it works](/#how-it-works) or the [docs](/docs).

Whether or not you use it, the principle stands: ask while the customer is still looking at the problem, and capture what the browser already knows.
`,
};

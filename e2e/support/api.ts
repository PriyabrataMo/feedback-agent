import { randomBytes } from "node:crypto";
import { API, API_URL, DEMO } from "./env";

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly body: any,
    request: string,
  ) {
    super(
      `${request} answered ${status} ${JSON.stringify(body)?.slice(0, 300)}`,
    );
  }
}

type Init = {
  token?: string;
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
};

/** One call to the dashboard or SDK API, as a script would make it. */
export async function call<T = any>(
  path: string,
  { token, method = "GET", body, headers }: Init = {},
): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    method,
    headers: {
      ...(body === undefined ? {} : { "content-type": "application/json" }),
      ...(token ? { authorization: `Bearer ${token}` } : {}),
      ...headers,
    },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const text = await res.text();
  const data = text ? JSON.parse(text) : undefined;
  if (!res.ok) throw new ApiError(res.status, data, `${method} ${path}`);
  return data as T;
}

export const rand = () => randomBytes(4).toString("hex");

export type User = { id: string; email: string; token: string };
export type Org = { id: string; name: string };
export type Project = {
  id: string;
  name: string;
  publicKey: string;
  origins: string[];
};
export type Role = "viewer" | "member" | "admin" | "owner";

const methods = {
  cached: undefined as Promise<{ dev: boolean; demo: boolean }> | undefined,
};
const authMethods = () => (methods.cached ??= call("/auth/methods"));

/**
 * A signed-in account. A disposable stack lets the suite make a new one per test (dev sign-in). A deployed
 * environment keeps that off, so there it is always the demo account.
 */
export async function signIn(label = "user"): Promise<User> {
  const { dev } = await authMethods();
  const session = dev
    ? await call("/auth/dev", {
        method: "POST",
        body: {
          email: `qa-e2e-${label}-${rand()}@showbug.test`,
          name: `QA ${label}`,
        },
      })
    : await call("/auth/demo", { method: "POST", body: DEMO });
  return {
    id: session.user.id,
    email: session.user.email,
    token: session.token,
  };
}

export const createOrg = (token: string, name: string): Promise<Org> =>
  call("/orgs", { token, method: "POST", body: { name } });

/**
 * An account made by dev sign-in is new, so it gets an organisation of its own. The demo account is one account
 * for every test, and an account can own only so many organisations, so it keeps a single `qa-e2e`.
 */
export async function orgFor(user: User): Promise<Org> {
  if ((await authMethods()).dev) {
    return createOrg(user.token, `qa-e2e-${rand()}`);
  }
  const find = async () =>
    (await call("/me", { token: user.token })).orgs.find(
      (org: Org) => org.name === "qa-e2e",
    );
  return (
    (await find()) ??
    createOrg(user.token, "qa-e2e").catch(async () => (await find())!)
  );
}

export async function createProject(
  token: string,
  orgId: string,
  name: string,
  origins: string[],
): Promise<Project> {
  const project = await call(`/orgs/${orgId}/projects`, {
    token,
    method: "POST",
    body: { name, allowedOrigins: origins },
  });
  return {
    id: project.id,
    name,
    publicKey: project.keys[0].publicKey,
    origins,
  };
}

/** A second account in the organisation, through the real invite flow. */
export async function addMember(
  owner: User,
  orgId: string,
  role: Role,
): Promise<User> {
  const member = await signIn(role);
  const invite = await call(`/orgs/${orgId}/invites`, {
    token: owner.token,
    method: "POST",
    body: { email: member.email, role },
  });
  await call(`/invites/${invite.token}/accept`, {
    token: member.token,
    method: "POST",
  });
  return member;
}

export type Recording = {
  url?: string;
  userId?: string;
  transcript?: { role: "user" | "agent"; text: string; at: number }[];
  context?: Record<string, unknown>;
  /** rrweb events, stored as the one replay segment. */
  events?: unknown[];
  /** One video chunk (WebM). */
  media?: Buffer;
  /** Leave the session recording instead of ending it. */
  open?: boolean;
};

/**
 * What a reporter says, for a session that should make a ticket: one that ends with nothing said and no page errors,
 * clicks or navigation makes none (apps/api/app/sessions.py, is_empty_report).
 */
export const SAID: NonNullable<Recording["transcript"]> = [
  { role: "user", text: "The pay button does nothing", at: 1 },
];

/** A session as the widget makes it: the SDK routes, with the project's key and one of its allowed origins. */
export async function record(
  project: Project,
  recording: Recording = {},
): Promise<string> {
  const origin = project.origins[0];
  const headers = { "x-public-key": project.publicKey, origin };
  const { sessionId } = await call("/sessions", {
    method: "POST",
    headers,
    body: {
      url: recording.url ?? `${origin}/`,
      user: recording.userId ? { userId: recording.userId } : undefined,
    },
  });
  if (recording.events) {
    await call(`/sessions/${sessionId}/events`, {
      method: "POST",
      headers,
      body: { seq: 0, events: recording.events },
    });
  }
  if (recording.media) {
    // The upload URL is signed for this many bytes, as the widget does with its chunk.
    const chunk = new Uint8Array(recording.media);
    const { url } = await call(`/sessions/${sessionId}/upload-url`, {
      method: "POST",
      headers,
      body: { seq: 0, contentType: "video/webm", size: chunk.byteLength },
    });
    const put = await fetch(url.startsWith("/") ? `${API_URL}${url}` : url, {
      method: "PUT",
      headers: { "content-type": "video/webm" },
      body: chunk,
    });
    if (!put.ok)
      throw new ApiError(put.status, await put.text(), "PUT the video chunk");
  }
  if (!recording.open) {
    await call(`/sessions/${sessionId}/end`, {
      method: "POST",
      headers,
      body: {
        transcript: recording.transcript ?? [],
        context: recording.context ?? null,
        usage: {},
      },
    });
  }
  return sessionId;
}

/** The cookie that remembers the organisation you were in. Not a secret: it only picks among your own. */
export const LAST_ORG_COOKIE = "sb_last_org";

/** The organisation /dashboard opens: the one you used last while you are still in it, else the first. */
export const pickOrg = <T extends { id: string }>(
  orgs: T[],
  last: string | undefined,
): T | undefined => orgs.find((org) => org.id === last) ?? orgs[0];

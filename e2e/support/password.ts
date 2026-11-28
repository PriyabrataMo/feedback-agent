import { randomBytes, scryptSync } from "node:crypto";

/** The `scrypt$N$r$p$salt$digest` form the API stores (apps/api/app/tenancy/passwords.py), so no hash is committed. */
export function scryptHash(password: string): string {
  const [N, r, p] = [2 ** 15, 8, 3];
  const salt = randomBytes(16);
  const digest = scryptSync(password.normalize("NFKC"), salt, 32, {
    N,
    r,
    p,
    maxmem: 128 * 1024 * 1024,
  });
  const b64 = (raw: Buffer) => raw.toString("base64url");
  return `scrypt$${N}$${r}$${p}$${b64(salt)}$${b64(digest)}`;
}

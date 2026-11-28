import { expect, test } from "bun:test";
import { normalizeOrigin, normalizeOrigins } from "../src/lib/origins";

test("a path after the origin is removed, and the person is told", () => {
  expect(normalizeOrigin("localhost:3012/app")).toEqual({
    origin: "http://localhost:3012",
    note: "localhost:3012/app was saved as http://localhost:3012 (path removed).",
  });
  expect(
    normalizeOrigin("https://app.example.com/billing?x=1#top").origin,
  ).toBe("https://app.example.com");
});

test("a missing scheme is added: http for local hosts, https for the rest", () => {
  expect(normalizeOrigin("localhost:3000").origin).toBe(
    "http://localhost:3000",
  );
  expect(normalizeOrigin("127.0.0.1:8080").origin).toBe(
    "http://127.0.0.1:8080",
  );
  expect(normalizeOrigin("shop.localhost").origin).toBe(
    "http://shop.localhost",
  );
  expect(normalizeOrigin("app.example.com").origin).toBe(
    "https://app.example.com",
  );
});

test("an origin that is already right is left alone, without a note", () => {
  expect(normalizeOrigin("https://app.example.com")).toEqual({
    origin: "https://app.example.com",
    note: null,
  });
  expect(normalizeOrigin("https://app.example.com/")).toEqual({
    origin: "https://app.example.com",
    note: null,
  });
});

test("case and default ports follow what browsers send", () => {
  expect(normalizeOrigin("HTTPS://App.Example.COM:443").origin).toBe(
    "https://app.example.com",
  );
  expect(normalizeOrigin("http://example.com:80").origin).toBe(
    "http://example.com",
  );
});

test("what is not an origin is returned as typed, for the API to refuse", () => {
  for (const bad of [
    "*.example.com",
    "ftp://example.com",
    "https://user:pw@example.com",
    "not a url",
    "",
  ]) {
    expect(normalizeOrigin(bad)).toEqual({ origin: bad, note: null });
  }
});

test("a list is split on lines, spaces and commas, normalised and deduplicated", () => {
  expect(
    normalizeOrigins(
      "https://a.com\nlocalhost:3000/x, http://localhost:3000  \n\nhttps://a.com/",
    ),
  ).toEqual({
    origins: ["https://a.com", "http://localhost:3000"],
    notes: [
      "localhost:3000/x was saved as http://localhost:3000 (path removed).",
    ],
  });
});

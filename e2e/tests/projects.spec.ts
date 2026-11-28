import { rand } from "../support/api";
import { act } from "../support/act";
import { API_URL, BASE_URL, UX_FIXES } from "../support/env";
import { expect, test } from "../support/fixtures";

test("create a project, copy its snippet, edit its origins, create and revoke a key", async ({
  owner,
}) => {
  const { page } = owner;
  const name = `qa-checkout-${rand()}`;

  await test.step("create the project", async () => {
    await page.goto(owner.dash);
    await act.click(page.getByRole("button", { name: "New project" }).first());
    const dialog = page.getByRole("dialog", { name: "New project" });
    await dialog.getByLabel("Name").fill(name);
    await dialog
      .getByLabel("Allowed origins")
      .fill("https://shop.test\nhttp://localhost:3000");
    await dialog.getByRole("button", { name: "Create project" }).click();

    await expect(page).toHaveURL(/\/projects\/prj_[\w-]+$/);
    await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
    await expect(page.getByText("Project ID")).toBeVisible();
  });

  const keys = page.getByRole("table");
  const snippet = page.getByRole("tabpanel").locator("code");
  let firstKey = "";

  await test.step("the snippet carries the key, and copies", async () => {
    await expect(keys.getByRole("row")).toHaveCount(2); // the header and the one key
    firstKey = (await keys.locator("code").first().textContent())!;
    expect(firstKey).toMatch(/^pk_/);

    const html = (await snippet.textContent())!;
    expect(html).toContain(`src="${BASE_URL}/sdk/loader.js"`);
    expect(html).toContain(`data-key="${firstKey}"`);
    expect(html).toContain(`data-api="${API_URL}"`);

    await act.click(
      page.getByRole("tabpanel").getByRole("button", { name: "Copy" }),
    );
    await expect(
      page.getByRole("tabpanel").getByRole("button", { name: "Copied" }),
    ).toBeVisible();
    expect(await page.evaluate(() => navigator.clipboard.readText())).toBe(
      html,
    );

    await page.getByRole("tab", { name: "Next.js" }).click();
    await expect(snippet).toContainText('from "next/script"');
    await expect(snippet).toContainText(`data-key="${firstKey}"`);
    await page.getByRole("tab", { name: "React" }).click();
    await expect(snippet).toContainText("export function Showbug");
  });

  await test.step("edit the allowed origins", async () => {
    const origins = page.getByLabel("Allowed origins");
    await expect(origins).toHaveValue(
      "https://shop.test\nhttp://localhost:3000",
    );

    if (UX_FIXES) {
      // A pasted address is tidied up: a missing scheme is added and a path dropped, and the toast says so.
      await origins.fill("https://shop.test/checkout\napp.shop.test");
      await page.getByRole("button", { name: "Save changes" }).click();
      await expect(page.getByText("Project saved")).toBeVisible();
      await expect(
        page.getByText(
          "https://shop.test/checkout was saved as https://shop.test (path removed).",
        ),
      ).toBeVisible();
      await expect(
        page.getByText("app.shop.test was saved as https://app.shop.test."),
      ).toBeVisible();

      await page.reload();
      await expect(page.getByLabel("Allowed origins")).toHaveValue(
        "https://shop.test\nhttps://app.shop.test",
      );

      // What is still not an origin (a wildcard here) is refused, beside the field.
      await act.fill(page.getByLabel("Allowed origins"), "*.shop.test");
      await page.getByRole("button", { name: "Save changes" }).click();
      await expect(
        page.getByText(
          /Each origin must look like https:\/\/app\.example\.com/,
        ),
      ).toBeVisible();
    } else {
      // Until the UX fixes an origin is saved as it is written.
      await origins.fill("https://shop.test\nhttps://app.shop.test");
      await page.getByRole("button", { name: "Save changes" }).click();
      await expect(page.getByText("Project saved")).toBeVisible();
      await page.reload();
      await expect(page.getByLabel("Allowed origins")).toHaveValue(
        "https://shop.test\nhttps://app.shop.test",
      );
    }
  });

  await test.step("create a labelled key", async () => {
    await page.reload();
    await act.fill(page.getByLabel("New key label (optional)"), "Staging");
    await page.getByRole("button", { name: "Create key" }).click();
    await expect(page.getByText("Key created")).toBeVisible();
    await expect(keys.getByRole("row")).toHaveCount(3);
    await expect(keys.getByRole("row", { name: /Staging/ })).toContainText(
      "Active",
    );
  });

  await test.step("revoke the first key", async () => {
    const first = keys.getByRole("row").filter({ hasText: firstKey });
    await first.getByRole("button", { name: "Revoke" }).click();
    const dialog = page.getByRole("dialog", { name: "Revoke this key?" });
    await expect(dialog).toContainText("This cannot be undone");
    await dialog.getByRole("button", { name: "Revoke key" }).click();

    await expect(page.getByText("Key revoked")).toBeVisible();
    await expect(first).toContainText("Revoked");
    await expect(first.getByRole("button", { name: "Revoke" })).toBeHidden();
    // The install snippet moves to a key that still works.
    await expect(page.getByRole("tab", { name: "HTML" })).toBeVisible();
    await page.getByRole("tab", { name: "HTML" }).click();
    await expect(snippet).not.toContainText(firstKey);
  });
});

test("the project list shows what was created", async ({ owner }) => {
  const { page } = owner;
  const name = `qa-list-${rand()}`;
  await page.goto(owner.dash);
  await act.click(page.getByRole("button", { name: "New project" }).first());
  const dialog = page.getByRole("dialog", { name: "New project" });
  await dialog.getByLabel("Name").fill(name);
  await dialog.getByLabel("Allowed origins").fill("https://list.example");
  await dialog.getByRole("button", { name: "Create project" }).click();
  await expect(page).toHaveURL(/\/projects\/prj_/);

  await page
    .getByRole("link", { name: "Projects", exact: true })
    .first()
    .click();
  const card = page
    .getByRole("article")
    .filter({ has: page.getByRole("link", { name }) });
  await expect(card).toContainText("https://list.example");
  await expect(card).toContainText("Active");
  await expect(card).toContainText("None yet"); // no report has been recorded
});

import { expect, type Page } from "@playwright/test";

export const USER = {
  email: process.env.E2E_CLERK_USER_USERNAME ?? "",
  password: process.env.E2E_CLERK_USER_PASSWORD ?? "",
};

// Clerk's fixed verification code for +clerk_test addresses.
export const TEST_CODE = "424242";

// Fills Clerk's sign-in form: email, then password, then a device-check code if asked.
export async function signInThroughForm(page: Page, email: string, password: string) {
  await page.getByLabel("Email address").fill(email);
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Continue", exact: true }).click();

  // Clerk may ask for an email code when signing in from a new device.
  // isVisible() does not wait, so wait explicitly and treat a timeout as "not asked".
  const code = page.getByRole("textbox", { name: /verification code/i });
  const asked = await code
    .waitFor({ state: "visible", timeout: 5_000 })
    .then(() => true)
    .catch(() => false);
  if (asked) {
    await code.pressSequentially(TEST_CODE);
  }
}

// Asserts the browser ended up on the given path (ignoring query strings).
export async function expectPath(page: Page, path: string) {
  await expect(page).toHaveURL(new RegExp(`^[^?#]*${path.replace(/\//g, "\\/")}(?:[?#]|$)`), {
    timeout: 15_000,
  });
}

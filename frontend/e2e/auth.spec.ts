import { clerk, setupClerkTestingToken } from "@clerk/testing/playwright";
import { createClerkClient } from "@clerk/nextjs/server";
import { expect, test } from "@playwright/test";
import { TEST_CODE, USER, expectPath, signInThroughForm } from "./helpers";

test.beforeEach(async ({ page }) => {
  expect(USER.email, "E2E_CLERK_USER_USERNAME missing from .env.local").not.toBe("");
  await setupClerkTestingToken({ page });
});

// 1. Sign-up is deliberately disabled (sign-in only), so this is expected to fail.
test("1. sign up with a new email, verify, land on /dashboard", async ({ page }) => {
  test.fail(true, "Sign-in only by product decision: there is no /sign-up page");
  const email = `blindspot-signup-${Date.now()}+clerk_test@example.com`;
  try {
    await page.goto("/sign-up");
    // Fail fast (not time out) so Playwright counts it as the expected failure.
    await expect(page.getByLabel("Email address")).toBeVisible({ timeout: 5_000 });
    await page.getByLabel("Email address").fill(email);
    // Short timeouts: /sign-up redirects to the sign-in form, which has no
    // password-on-first-step or code box, and a timeout would not count as "expected".
    await page.getByLabel("Password", { exact: true }).fill(`Bs-${Date.now()}-signup`, { timeout: 5_000 });
    await page.getByRole("button", { name: "Continue", exact: true }).click({ timeout: 5_000 });
    await page
      .getByRole("textbox", { name: /verification code/i })
      .pressSequentially(TEST_CODE, { timeout: 5_000 });
    await expectPath(page, "/dashboard");
  } finally {
    // Remove any user this test managed to create.
    const client = createClerkClient({ secretKey: process.env.CLERK_SECRET_KEY });
    const { data } = await client.users.getUserList({ emailAddress: [email] });
    await Promise.all(data.map((u) => client.users.deleteUser(u.id)));
  }
});

test("2. sign in with correct credentials lands on the home page", async ({ page }) => {
  await page.goto("/sign-in");
  await signInThroughForm(page, USER.email, USER.password);
  await expectPath(page, "/");
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
});

test("3. sign in with wrong password shows an error and stays on sign-in", async ({ page }) => {
  await page.goto("/sign-in");
  await page.getByLabel("Email address").fill(USER.email);
  await page.getByRole("button", { name: "Continue", exact: true }).click();
  await page.getByLabel("Password", { exact: true }).fill("definitely-not-the-password");
  await page.getByRole("button", { name: "Continue", exact: true }).click();

  await expect(page.getByText(/password is incorrect/i).first()).toBeVisible();
  // Still inside Clerk's sign-in flow (e.g. /sign-in/factor-one), not signed in.
  await expect(page).toHaveURL(/\/sign-in(\/[\w-]+)?(\?|$)/);
});

test("5. /dashboard while signed out redirects to /sign-in", async ({ page }) => {
  await page.goto("/dashboard");
  await expectPath(page, "/sign-in");
});

test("6. signing in after that redirect returns to /dashboard", async ({ page }) => {
  await page.goto("/dashboard");
  await expectPath(page, "/sign-in");
  await signInThroughForm(page, USER.email, USER.password);
  await expectPath(page, "/dashboard");
});

test("7. after sign-out, /dashboard redirects to /sign-in", async ({ page }) => {
  await page.goto("/sign-in");
  // Ticket-based sign-in skips the new-device email check.
  await clerk.signIn({ page, emailAddress: USER.email });
  await page.goto("/dashboard");
  await expectPath(page, "/dashboard");

  await clerk.signOut({ page });
  await page.goto("/dashboard");
  await expectPath(page, "/sign-in");
});

import { clerkSetup } from "@clerk/testing/playwright";
import { test as setup } from "@playwright/test";

setup.describe.configure({ mode: "serial" });

// Fetches a Clerk testing token so bot protection lets the tests through.
setup("clerk testing token", async () => {
  await clerkSetup();
});

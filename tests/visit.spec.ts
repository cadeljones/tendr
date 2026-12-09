import { expect, test, type Page } from "@playwright/test";

async function signIn(page: Page, role: "provider" | "triager") {
  await page.goto(role === "provider" ? "/provider/" : "/triage/");
  await page.getByLabel("Username").fill(role);
  await page.getByLabel("Password", { exact: true }).fill(`${role}-demo-2026!`);
  await page.getByRole("button", { name: "Sign in" }).click();
}

async function fillReport(page: Page, observations: string) {
  const name = "Robin Example";
  await page.getByRole("combobox").selectOption({ label: name });
  await page.getByLabel("Observations").fill(observations);
  await page.getByLabel("Pulse").fill("78");
  await page.getByLabel("Blood pressure").fill("120/80");
  await page
    .getByLabel("Video and photos", { exact: true })
    .setInputFiles("demo.mp4");
  return name;
}

test("provider submission reaches triage with pending media, then plays and closes @smoke", async ({
  browser,
  baseURL,
}) => {
  const provider = await browser.newPage({ baseURL });
  const triage = await browser.newPage({ baseURL });
  let allowUpload!: () => void;
  const uploadGate = new Promise<void>((resolve) => {
    allowUpload = resolve;
  });
  await provider.route("**/*partNumber=*", async (route) => {
    if (route.request().method() === "PUT") await uploadGate;
    await route.continue();
  });

  try {
    await signIn(triage, "triager");
    await expect(triage.getByText("Live updates connected")).toBeVisible();
    await signIn(provider, "provider");
    const observations = "Synthetic M1: provider checked in after the visit.";
    const patient = await fillReport(provider, observations);
    await provider.getByRole("button", { name: "Submit report" }).click();
    await expect(provider.getByText("Report submitted.")).toBeVisible();

    await triage
      .getByRole("button", { name: new RegExp(patient) })
      .first()
      .click();
    await expect(triage.getByText(observations)).toBeVisible();
    await expect(
      triage.getByText(/Uploading or preparing preview/),
    ).toBeVisible();
    await triage.getByLabel("Follow-up outcome").fill("Left a message");
    await triage.getByRole("button", { name: "Record outreach" }).click();
    await expect(
      triage.getByText("Last outreach: Left a message"),
    ).toBeVisible();
    await triage.getByRole("button", { name: "Mark reviewed" }).click();
    await expect(
      triage.getByText("Current report and available media reviewed."),
    ).toBeVisible();
    await triage.getByLabel("Flag reason").fill("Needs a same-day callback");

    allowUpload();
    await expect(
      triage.getByText("New video is ready to review."),
    ).toBeVisible();
    await expect(triage.getByLabel("Flag reason")).toHaveValue(
      "Needs a same-day callback",
    );
    await triage.getByRole("button", { name: "Play video" }).click();
    await expect
      .poll(() =>
        triage
          .locator("video")
          .evaluate((video: HTMLVideoElement) => video.readyState),
      )
      .toBeGreaterThanOrEqual(2);
    await triage.locator("video").evaluate(async (video: HTMLVideoElement) => {
      video.muted = true;
      await video.play();
    });
    await expect
      .poll(() =>
        triage
          .locator("video")
          .evaluate((video: HTMLVideoElement) => video.currentTime),
      )
      .toBeGreaterThan(0);

    await triage.getByRole("button", { name: "Mark reviewed" }).click();
    await expect(
      triage.getByText("Current report and available media reviewed."),
    ).toBeVisible();
    await triage.getByRole("button", { name: "Flag high risk" }).click();
    await expect(triage.getByText(/Needs a same-day callback/)).toBeVisible();
    await triage
      .getByLabel("Follow-up outcome")
      .fill("Office reached the patient");
    await triage.getByRole("button", { name: "Complete follow-up" }).click();
    await expect(
      triage.getByText("Follow-up complete: Office reached the patient"),
    ).toBeVisible();
  } finally {
    allowUpload();
    await Promise.all([provider.close(), triage.close()]);
  }
});

test("resumes after losing a part without resending completed parts @recovery", async ({
  page,
}) => {
  const writes: string[] = [];
  let lost = false;
  await page.route("**/*partNumber=*", async (route) => {
    if (route.request().method() !== "PUT") return route.continue();
    const part =
      new URL(route.request().url()).searchParams.get("partNumber") ?? "";
    writes.push(part);
    if (part === "2" && !lost) {
      lost = true;
      return route.abort("internetdisconnected");
    }
    await route.continue();
  });

  await signIn(page, "provider");
  const observations = "Synthetic M1: keep this report after a dropout.";
  await fillReport(page, observations);
  const retry = page.getByRole("button", { name: "Retry upload" });
  await expect(retry).toBeVisible();
  expect(writes).toEqual(["1", "2"]);
  await expect(page.getByLabel("Observations")).toHaveValue(observations);
  await retry.click();
  await expect(
    page.getByText("Video uploaded. Processing may still be pending."),
  ).toBeVisible();
  expect(writes.filter((part) => part === "1")).toHaveLength(1);
  expect(writes.filter((part) => part === "2")).toHaveLength(2);
  await page.getByRole("button", { name: "Submit report" }).click();
  await expect(page.getByText("Report submitted.")).toBeVisible();
});

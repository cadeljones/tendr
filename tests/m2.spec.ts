import { readFile } from "node:fs/promises";
import { expect, test, type Page } from "@playwright/test";

async function signIn(
  page: Page,
  app: "provider" | "triage",
  username: string,
  password: string,
) {
  await page.goto(`/${app}/`);
  await page.getByLabel("Username").fill(username);
  await page.getByLabel("Password", { exact: true }).fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
}

test("an open triage tab receives a browser amendment and iPhone-format media @m2", async ({
  browser,
  baseURL,
}) => {
  const provider = await browser.newPage({ baseURL });
  const reviewer = await browser.newPage({ baseURL });
  try {
    await signIn(reviewer, "triage", "triager", "triager-demo-2026!");
    await expect(reviewer.getByText("Live updates connected")).toBeVisible();
    const session = await reviewer.request.get("/api/auth/session");
    const triageHeaders = { "X-CSRF-Token": (await session.json()).csrfToken };
    const patientName = `Synthetic amendment patient ${Date.now()}`;
    const patient = await reviewer.request.post("/api/office/patients", {
      headers: triageHeaders,
      data: { name: patientName },
    });
    expect(patient.status()).toBe(200);
    await signIn(provider, "provider", "provider", "provider-demo-2026!");

    const observations = `First synthetic observation ${Date.now()}`;
    await provider.getByRole("combobox").selectOption({ label: patientName });
    await provider.getByLabel("Observations").fill(observations);
    await provider.getByLabel("Pulse").fill("78");
    await provider.getByLabel("Blood pressure").fill("120/80");
    const [submitted] = await Promise.all([
      provider.waitForResponse(
        (response) =>
          new URL(response.url()).pathname === "/api/reports" &&
          response.request().method() === "POST",
      ),
      provider.getByRole("button", { name: "Submit report" }).click(),
    ]);
    expect(submitted.status()).toBe(200);
    const { id } = await submitted.json();

    await reviewer
      .getByRole("button", { name: new RegExp(patientName) })
      .click();
    await expect(
      reviewer.getByText(observations, { exact: true }),
    ).toBeVisible();
    await reviewer.getByRole("button", { name: "Claim case" }).click();
    await expect(reviewer.getByText("Assigned to triager (you)")).toBeVisible();
    await reviewer.getByRole("button", { name: "Mark reviewed" }).click();
    await expect(
      reviewer.getByText("Current report and available media reviewed."),
    ).toBeVisible();
    await reviewer
      .getByLabel("Flag reason")
      .fill("Unsaved note before the amendment");

    await provider
      .getByRole("button", { name: "View versions" })
      .first()
      .click();
    await provider.getByRole("button", { name: "Amend version 1" }).click();
    const corrected = `Corrected synthetic observation ${Date.now()}`;
    const amendment = provider.locator("form:visible").filter({
      has: provider.getByRole("heading", { name: "Amend version 1" }),
    });
    await amendment.getByLabel("Observations").fill(corrected);
    await amendment.getByLabel("Pulse").fill("82");
    await provider
      .locator('input[type="file"][multiple]:visible')
      .setInputFiles([
        {
          name: "portrait.heic",
          mimeType: "application/octet-stream",
          buffer: await readFile("phone/portrait.heic"),
        },
        {
          name: "portrait.mov",
          mimeType: "video/quicktime",
          buffer: await readFile("phone/portrait.mov"),
        },
      ]);
    await provider.getByRole("button", { name: "Submit amendment" }).click();
    await expect(
      provider.getByText("Amendment submitted as version 2."),
    ).toBeVisible();
    await expect(reviewer.getByText(corrected, { exact: true })).toBeVisible();
    await expect(reviewer.getByLabel("Flag reason")).toHaveValue(
      "Unsaved note before the amendment",
    );
    await expect(reviewer.getByText("Assigned to triager (you)")).toBeVisible();
    await expect(
      reviewer.getByText("New amended version 2 needs review."),
    ).toBeVisible();

    const versions = await provider.request.get(`/api/reports/${id}/versions`);
    expect(versions.status()).toBe(200);
    expect(await versions.json()).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ version: 1, observations, attachments: [] }),
        expect.objectContaining({ version: 2, observations: corrected }),
      ]),
    );
    const staleReview = await reviewer.request.post(
      `/api/triage/${id}/review`,
      {
        headers: triageHeaders,
        data: { version: 1, readyAttachmentIds: [] },
      },
    );
    expect(staleReview.status()).toBe(409);

    await reviewer.getByRole("button", { name: "View photo" }).click();
    const photo = reviewer.getByRole("img", { name: "Photo: portrait.heic" });
    await expect
      .poll(() =>
        photo.evaluate(
          (image: HTMLImageElement) =>
            image.naturalWidth > 0 && image.naturalHeight > image.naturalWidth,
        ),
      )
      .toBe(true);
    await reviewer.getByRole("button", { name: "Play video" }).click();
    await expect
      .poll(() =>
        reviewer
          .locator("video")
          .evaluate(
            (video: HTMLVideoElement) =>
              video.videoWidth > 0 && video.videoHeight > video.videoWidth,
          ),
      )
      .toBe(true);

    await reviewer.getByRole("button", { name: "Mark reviewed" }).click();
    await expect(
      reviewer.getByText("Current report and available media reviewed."),
    ).toBeVisible();
    const staleClose = await reviewer.request.post(
      `/api/triage/${id}/follow-up`,
      {
        headers: triageHeaders,
        data: {
          version: 1,
          outcome: "Stale follow-up from before the amendment",
        },
      },
    );
    expect(staleClose.status()).toBe(409);
    await reviewer
      .getByLabel("Follow-up outcome")
      .fill("Corrected report followed up");
    await reviewer.getByRole("button", { name: "Complete follow-up" }).click();
    await expect(
      reviewer.getByText("Follow-up complete: Corrected report followed up"),
    ).toBeVisible();
  } finally {
    await Promise.all([provider.close(), reviewer.close()]);
  }
});

test("office patients are available to a new provider without assignment @m2", async ({
  browser,
  baseURL,
}) => {
  const office = await browser.newPage({ baseURL });
  const provider = await browser.newPage({ baseURL });
  const username = `provider-${Date.now()}`;
  const patient = `Synthetic patient ${Date.now()}`;
  try {
    await signIn(office, "triage", "triager", "triager-demo-2026!");
    await office.getByRole("button", { name: "Office settings" }).click();
    const accounts = office.getByRole("region", { name: "Office accounts" });
    await accounts.getByLabel("Username").fill(username);
    await accounts.getByRole("button", { name: "Create account" }).click();
    const credential = office.getByRole("region", {
      name: "New sign-in credential",
    });
    await expect(credential).toBeVisible();
    const oneTime = await credential.locator("code").textContent();
    expect(oneTime).toMatch(/^[2-9A-HJ-NP-Z]{8}$/);
    await credential.getByRole("button", { name: "Dismiss password" }).click();
    await expect(credential).toBeHidden();

    const patients = office.getByRole("region", { name: "Office patients" });
    await patients.getByLabel("Patient name").fill(patient);
    await patients.getByRole("button", { name: "Create patient" }).click();
    await expect(office.getByText(`Created patient ${patient}.`)).toBeVisible();

    // Following the wrong portal link must not strand a first-time user.
    await signIn(provider, "triage", username, oneTime!);
    await expect(
      provider.getByRole("button", { name: "Set password" }),
    ).toBeVisible();
    expect((await provider.request.get("/api/patients")).status()).toBe(403);
    await provider.getByLabel("New password").fill("synthetic-provider-2026!");
    await provider
      .getByLabel(/Confirm.*password/i)
      .fill("synthetic-provider-2026!");
    await provider.getByRole("button", { name: "Set password" }).click();
    await provider.locator('a[href="/provider/"]').click();
    await provider.getByRole("combobox").selectOption({ label: patient });

    await accounts.getByRole("button", { name: `Revoke ${username}` }).click();
    await accounts.getByRole("button", { name: "Confirm revoke" }).click();
    await expect(office.getByText(`Revoked ${username}.`)).toBeVisible();
    expect((await provider.request.get("/api/auth/session")).status()).toBe(
      401,
    );
  } finally {
    await Promise.all([office.close(), provider.close()]);
  }
});

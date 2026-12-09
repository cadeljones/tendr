// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AppRoot } from "@tendr/shared/ui";
import type {
  Amendment,
  Report,
  Session,
  SubmitReport,
} from "@tendr/shared/api";
import { Provider } from "./provider";

const session: Session = {
  user: { id: "provider", role: "provider", username: "demo" },
  csrfToken: "csrf",
  setupRequired: false,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function reportFixture(changes: Partial<Report> = {}): Report {
  const report = {
    id: "report",
    patientId: "patient",
    patientName: "Demo Patient",
    version: 1,
    observations: "Original observations",
    vitals: { pulse: 70, bloodPressure: "120/80" },
    attachments: [],
    reviewedVersion: null,
    reviewedAttachmentIds: [],
    flagReason: null,
    lastOutreach: null,
    followUpOutcome: null,
    assigneeId: null,
    assigneeUsername: null,
    history: [],
    ...changes,
  };
  return report;
}

function mountProvider() {
  return render(
    <AppRoot>
      <Provider session={session} />
    </AppRoot>,
  );
}

async function selectPatient() {
  await screen.findByRole("option", { name: "Demo Patient" });
  fireEvent.change(screen.getByLabelText("Patient"), {
    target: { value: "patient" },
  });
}

it("submits with declared media, reuses the submission key, and resumes a storage-accepted part after dropout", async () => {
  const signedParts: number[] = [];
  const uploadedSizes: number[] = [];
  const submissions: SubmitReport[] = [];
  let report: Report | undefined;
  let creates = 0;
  let completes = 0;
  let disconnect: () => void = () => {
    throw new Error("PUT not started");
  };

  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (options?.method === "POST") {
        expect(new Headers(options.headers).get("X-CSRF-Token")).toBe("csrf");
      }
      switch (url) {
        case "/api/patients":
          return Response.json([{ id: "patient", name: "Demo Patient" }]);
        case "/api/reports": {
          if (options?.method !== "POST")
            return Response.json(report ? [report] : []);
          const body = JSON.parse(String(options.body)) as SubmitReport;
          submissions.push(body);
          const attachment = {
            id: "video",
            filename: "visit.mp4",
            status: "pending",
            kind: "video",
          } as const;
          report = reportFixture({
            vitals: body.vitals,
            observations: body.observations,
            attachments: [attachment],
          });
          if (submissions.length === 1)
            throw new TypeError("response lost after commit");
          return Response.json(report);
        }
        case "/api/uploads":
          creates += 1;
          return Response.json({ id: "video", partSize: 3 });
        case "/api/uploads/video":
          return Response.json({
            id: "video",
            partSize: 3,
            completedParts: [{ partNumber: 1, etag: '"accepted"' }],
          });
        case "/api/uploads/video/parts": {
          const { partNumber } = JSON.parse(String(options?.body));
          signedParts.push(partNumber);
          return Response.json({
            url: `https://storage.invalid/part/${partNumber}`,
          });
        }
        case "https://storage.invalid/part/1":
        case "https://storage.invalid/part/2":
          expect(options?.credentials).toBe("omit");
          expect(new Headers(options?.headers).has("X-CSRF-Token")).toBe(false);
          uploadedSizes.push((options?.body as Blob).size);
          if (url.endsWith("/1"))
            return new Promise<Response>((_, reject) => {
              disconnect = () => reject(new TypeError("offline"));
            });
          return new Response(null, { status: 200 });
        case "/api/uploads/video/complete":
          expect(JSON.parse(String(options?.body))).toEqual({});
          completes += 1;
          return Response.json(report?.attachments[0]);
        default:
          throw new Error(`Unexpected URL: ${url}`);
      }
    }),
  );

  mountProvider();
  await selectPatient();
  fireEvent.change(screen.getByLabelText("Observations"), {
    target: { value: "Visit note" },
  });
  fireEvent.change(screen.getByLabelText("Pulse"), { target: { value: "70" } });
  fireEvent.change(screen.getByLabelText("Blood pressure"), {
    target: { value: "120/80" },
  });
  const file = new File(["media"], "visit.mp4", { type: "video/mp4" });
  fireEvent.change(screen.getByLabelText("Video"), {
    target: { files: [file] },
  });
  await waitFor(() => expect(uploadedSizes).toEqual([3]));

  fireEvent.click(screen.getByRole("button", { name: "Submit report" }));
  await screen.findByRole("alert");
  fireEvent.click(screen.getByRole("button", { name: "Submit report" }));
  await screen.findByText("Report submitted.");
  expect(submissions).toHaveLength(2);
  expect(submissions[0]).toEqual(submissions[1]);
  expect(submissions[0]).toMatchObject({
    attachmentIds: ["video"],
    observations: "Visit note",
    vitals: { pulse: 70, bloodPressure: "120/80" },
  });
  expect(completes).toBe(0);

  disconnect();
  fireEvent.click(await screen.findByRole("button", { name: "Retry upload" }));
  await screen.findByText("Video uploaded. Processing may still be pending.");
  expect(creates).toBe(1);
  expect(signedParts).toEqual([1, 2]);
  expect(uploadedSizes).toEqual([3, 2]);
  expect(completes).toBe(1);
  expect(
    (screen.getByLabelText("Observations") as HTMLTextAreaElement).value,
  ).toBe("Visit note");
  expect((screen.getByLabelText("Pulse") as HTMLInputElement).value).toBe("70");
  expect(
    (screen.getByLabelText("Blood pressure") as HTMLInputElement).value,
  ).toBe("120/80");
  expect((screen.getByLabelText("Video") as HTMLInputElement).files?.[0]).toBe(
    file,
  );
});

it("declares mixed iPhone files independently and retries only the paused file", async () => {
  const declarations: Record<string, string>[] = [];
  const puts: string[] = [];
  let submitted: SubmitReport | undefined;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      if (url === "/api/patients")
        return Response.json([{ id: "patient", name: "Demo Patient" }]);
      if (url === "/api/reports") {
        if (options?.method !== "POST")
          return Response.json(submitted ? [reportFixture(submitted)] : []);
        submitted = JSON.parse(String(options.body)) as SubmitReport;
        return Response.json(reportFixture(submitted));
      }
      if (url === "/api/uploads") {
        const body = JSON.parse(String(options?.body)) as Record<
          string,
          string
        >;
        declarations.push(body);
        return Response.json({ id: body.filename, partSize: 10 });
      }
      if (url === "/api/uploads/clip.MOV")
        return Response.json({
          id: "clip.MOV",
          partSize: 10,
          completedParts: [],
        });
      const multipart = url.match(/^\/api\/uploads\/(.+)\/(parts|complete)$/);
      if (multipart)
        return Response.json({
          url: `https://storage.invalid/${multipart[1]}`,
        });
      if (url.startsWith("https://storage.invalid/")) {
        const firstMov = url.endsWith("clip.MOV") && !puts.includes(url);
        puts.push(url);
        if (firstMov) throw new TypeError("offline");
        return new Response(null, { status: 200 });
      }
      throw new Error(`Unexpected URL: ${url}`);
    }),
  );

  mountProvider();
  await selectPatient();
  fireEvent.change(screen.getByLabelText("Observations"), {
    target: { value: "Unsent visit note" },
  });
  fireEvent.change(screen.getByLabelText("Pulse"), { target: { value: "82" } });
  fireEvent.change(screen.getByLabelText("Blood pressure"), {
    target: { value: "115/71" },
  });
  fireEvent.change(screen.getByLabelText("Video"), {
    target: {
      files: [
        new File(["video"], "clip.MOV"),
        new File(["photo"], "photo.HEIC"),
      ],
    },
  });
  await screen.findByText("Image uploaded. Processing may still be pending.");
  const selections = screen.getByRole("list", { name: "Selected files" });
  const retry = await within(selections).findByRole("button", {
    name: "Retry upload",
  });
  expect(declarations).toMatchObject([
    { filename: "clip.MOV", contentType: "video/quicktime" },
    { filename: "photo.HEIC", contentType: "image/heic" },
  ]);
  fireEvent.click(screen.getByRole("button", { name: "Submit report" }));
  await screen.findByText("Report submitted.");
  expect(submitted).toMatchObject({
    observations: "Unsent visit note",
    vitals: { pulse: 82, bloodPressure: "115/71" },
    attachmentIds: ["clip.MOV", "photo.HEIC"],
  });
  fireEvent.click(retry);
  await screen.findByText("Video uploaded. Processing may still be pending.");
  expect(puts.filter((url) => url.endsWith("photo.HEIC"))).toHaveLength(1);
  expect(puts.filter((url) => url.endsWith("clip.MOV"))).toHaveLength(2);
  expect(declarations).toHaveLength(2);
});

it("amends the selected version with explicit removals and replacements, leaving history and the new draft intact", async () => {
  const originalAttachments = [
    {
      id: "old-photo",
      filename: "old.jpg",
      status: "abandoned",
      kind: "image",
    } as const,
    {
      id: "remove-video",
      filename: "remove.mov",
      status: "abandoned",
      kind: "video",
    } as const,
  ];
  const original = reportFixture({ attachments: originalAttachments });
  let current = original;
  const amendments: Amendment[] = [];
  let finishReplacement!: (response: Response) => void;
  const replacementTransfer = new Promise<Response>((resolve) => {
    finishReplacement = resolve;
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      switch (url) {
        case "/api/patients":
          return Response.json([{ id: "patient", name: "Demo Patient" }]);
        case "/api/reports":
          return Response.json([current]);
        case "/api/reports/report":
          return Response.json(current);
        case "/api/reports/report/versions":
          return Response.json(
            current === original ? [original] : [current, original],
          );
        case "/api/uploads": {
          const body = JSON.parse(String(options?.body));
          expect(body.patientId).toBe("patient");
          return Response.json({ id: body.filename, partSize: 10 });
        }
        case "/api/reports/report/amend": {
          const body = JSON.parse(String(options?.body)) as Amendment;
          amendments.push(body);
          expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe(
            "csrf",
          );
          current = reportFixture({
            version: 2,
            observations: body.observations,
            vitals: body.vitals,
            attachments: body.attachmentIds.map((id) => ({
              id,
              filename: id,
              kind: "image",
              status: "pending",
            })),
          });
          return Response.json(current);
        }
      }
      if (url === "/api/uploads/replacement.HEIF/parts")
        return Response.json({ url: "https://storage.invalid/replacement" });
      if (/^\/api\/uploads\/.+\/parts$/.test(url))
        return Response.json({ url: "https://storage.invalid/part" });
      if (url === "https://storage.invalid/replacement")
        return replacementTransfer;
      if (url === "https://storage.invalid/part")
        return new Response(null, { status: 200 });
      if (/^\/api\/uploads\/.+\/complete$/.test(url)) return Response.json({});
      throw new Error(`Unexpected URL: ${url}`);
    }),
  );

  mountProvider();
  await selectPatient();
  fireEvent.change(screen.getByLabelText("Observations"), {
    target: { value: "Separate draft" },
  });
  fireEvent.click(await screen.findByRole("button", { name: "View versions" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Amend version 1" }),
  );
  const editor = within(
    screen.getByRole("heading", { name: "Amend version 1" }).closest("form")!,
  );
  expect(
    (editor.getByLabelText("Observations") as HTMLTextAreaElement).value,
  ).toBe("Original observations");
  fireEvent.change(editor.getByLabelText("Observations"), {
    target: { value: "Corrected observations" },
  });
  fireEvent.change(editor.getByLabelText("Pulse"), { target: { value: "77" } });
  fireEvent.click(editor.getByRole("button", { name: "Remove remove.mov" }));
  fireEvent.change(editor.getByLabelText("Replace old.jpg"), {
    target: { files: [new File(["photo"], "replacement.HEIF")] },
  });
  fireEvent.change(editor.getByLabelText("Video"), {
    target: {
      files: [new File(["photo"], "extra.jpg", { type: "image/jpeg" })],
    },
  });
  const save = editor.getByRole("button", {
    name: "Submit amendment",
  }) as HTMLButtonElement;
  await waitFor(() => expect(save.disabled).toBe(false));
  fireEvent.click(save);
  await screen.findByText("Amendment submitted as version 2.");
  expect(amendments).toEqual([
    {
      baseVersion: 1,
      idempotencyKey: expect.any(String),
      observations: "Corrected observations",
      vitals: { pulse: 77, bloodPressure: "120/80" },
      attachmentIds: ["replacement.HEIF", "extra.jpg"],
    },
  ]);
  const done = editor.getByRole("button", {
    name: "Finish amendment",
  }) as HTMLButtonElement;
  expect(done.disabled).toBe(true);
  finishReplacement(new Response(null, { status: 200 }));
  await waitFor(() => expect(done.disabled).toBe(false));
  fireEvent.click(done);
  expect(
    (screen.getByLabelText("Observations") as HTMLTextAreaElement).value,
  ).toBe("Separate draft");
  fireEvent.click(
    await screen.findByRole("button", { name: "View version 1" }),
  );
  expect(screen.getByText("Historical version 1")).toBeTruthy();
  expect(screen.getByText("Original observations")).toBeTruthy();
  expect(screen.getByText("old.jpg", { exact: false })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Amend version 1" })).toBeNull();
});

it("keeps all edited fields and the pinned base after a concurrent amendment conflict", async () => {
  let current = reportFixture();
  const amendments: Amendment[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      switch (url) {
        case "/api/patients":
          return Response.json([]);
        case "/api/reports":
        case "/api/reports/report/versions":
          return Response.json([current]);
        case "/api/reports/report":
          return Response.json(current);
        case "/api/reports/report/amend": {
          amendments.push(JSON.parse(String(options?.body)));
          current = reportFixture({
            version: 2,
            observations: "Newer tab’s observations",
          });
          return Response.json(
            { detail: "Report version changed" },
            { status: 409 },
          );
        }
        default:
          throw new Error(`Unexpected URL: ${url}`);
      }
    }),
  );

  mountProvider();
  fireEvent.click(await screen.findByRole("button", { name: "View versions" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Amend version 1" }),
  );
  const editor = within(
    screen.getByRole("heading", { name: "Amend version 1" }).closest("form")!,
  );
  const fields = {
    Observations: "Keep my note",
    Pulse: "82",
    "Blood pressure": "115/71",
  };
  for (const [label, value] of Object.entries(fields)) {
    fireEvent.change(editor.getByLabelText(label), { target: { value } });
  }
  fireEvent.click(editor.getByRole("button", { name: "Submit amendment" }));
  await editor.findByText("Report version changed");
  await editor.findByText(/Version 2 is now current/);
  for (const [label, value] of Object.entries(fields)) {
    expect((editor.getByLabelText(label) as HTMLInputElement).value).toBe(
      value,
    );
  }
  fireEvent.click(editor.getByRole("button", { name: "Submit amendment" }));
  await waitFor(() => expect(amendments).toHaveLength(2));
  expect(amendments[0]?.baseVersion).toBe(1);
  expect(amendments[1]).toEqual(amendments[0]);
});

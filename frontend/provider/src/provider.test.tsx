// @vitest-environment jsdom
import {
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AppRoot } from "@tendr/shared/ui";
import type { Report, Session, SubmitReport } from "@tendr/shared/api";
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
          report = {
            id: "report",
            patientName: "Demo Patient",
            version: 1,
            vitals: body.vitals,
            observations: body.observations,
            attachments: [
              { id: "video", filename: "visit.mp4", status: "pending" },
            ],
            reviewedVersion: null,
            reviewedAttachmentIds: [],
            flagReason: null,
            lastOutreach: null,
            followUpOutcome: null,
          };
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

  render(
    <AppRoot>
      <Provider session={session} />
    </AppRoot>,
  );
  await screen.findByRole("option", { name: "Demo Patient" });
  fireEvent.change(screen.getByLabelText("Patient"), {
    target: { value: "patient" },
  });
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

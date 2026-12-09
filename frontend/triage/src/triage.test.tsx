// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { AppRoot } from "@tendr/shared/ui";
import type { Report, Session } from "@tendr/shared/api";
import { Triage } from "./triage";

const session: Session = {
  user: { id: "triager", role: "triager", username: "demo" },
  csrfToken: "csrf",
  setupRequired: false,
};

const original: Report = {
  id: "report",
  patientId: "patient",
  submittedAt: "2026-12-09T09:00:00Z",
  updatedAt: "2026-12-09T09:00:00Z",
  version: 1,
  patientName: "Demo Patient",
  observations: "Visit notes",
  vitals: { pulse: 70, bloodPressure: "120/80" },
  attachments: [
    { id: "video", filename: "visit.mp4", status: "pending", kind: "video" },
  ],
  reviewedVersion: 1,
  reviewedAttachmentIds: [],
  flagReason: null,
  lastOutreach: null,
  followUpOutcome: null,
  assigneeId: null,
  assigneeUsername: null,
  history: [],
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function mockStream() {
  const stream = new EventTarget();
  const close = vi.fn();
  vi.stubGlobal(
    "EventSource",
    class {
      constructor(url: string) {
        expect(url).toBe("/api/events");
      }
      addEventListener = stream.addEventListener.bind(stream);
      close = close;
    },
  );
  return { stream, close };
}

it("refetches on invalidate and reconnect, keeps notes, and reviews the new ready-media snapshot", async () => {
  const { stream, close } = mockStream();
  let report = original;
  let reviews = 0;
  let queueReads = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      switch (url) {
        case "/api/triage":
          queueReads += 1;
          return Response.json([report]);
        case "/api/triage/report":
          return Response.json(report);
        case "/api/triage/report/review": {
          expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe(
            "csrf",
          );
          expect(JSON.parse(String(options?.body))).toEqual({
            version: 1,
            readyAttachmentIds: ["video"],
          });
          report = { ...report, reviewedAttachmentIds: ["video"] };
          reviews += 1;
          return Response.json(report);
        }
        default:
          throw new Error(`Unexpected URL: ${url}`);
      }
    }),
  );

  const { unmount } = render(
    <AppRoot>
      <Triage session={session} />
    </AppRoot>,
  );
  await screen.findByText("Current report and available media reviewed.");
  fireEvent.change(screen.getByLabelText("Flag reason"), {
    target: { value: "Draft flag" },
  });
  fireEvent.change(screen.getByLabelText("Follow-up outcome"), {
    target: { value: "Draft outreach" },
  });
  report = {
    ...report,
    attachments: [{ ...report.attachments[0], status: "ready" }],
  };
  act(() => stream.dispatchEvent(new Event("invalidate")));
  await screen.findByRole("button", { name: "Play video" });
  await screen.findByText("New video is ready to review.");
  fireEvent.click(screen.getByRole("button", { name: "Mark reviewed" }));
  await screen.findByText("Current report and available media reviewed.");
  expect(reviews).toBe(1);

  act(() => stream.dispatchEvent(new Event("error")));
  await screen.findByText("Live updates paused");
  const readsBeforeReconnect = queueReads;
  report = { ...report, observations: "Refetched after reconnect" };
  act(() => stream.dispatchEvent(new Event("open")));
  await screen.findByText("Refetched after reconnect");
  await waitFor(() => expect(queueReads).toBeGreaterThan(readsBeforeReconnect));
  expect(
    (screen.getByLabelText("Flag reason") as HTMLTextAreaElement).value,
  ).toBe("Draft flag");
  expect(
    (screen.getByLabelText("Follow-up outcome") as HTMLTextAreaElement).value,
  ).toBe("Draft outreach");
  unmount();
  expect(close).toHaveBeenCalledTimes(1);
});

it("keeps notes on amendment, separates the late media alert, and closes only the current revision", async () => {
  const { stream } = mockStream();
  let report = original;
  let releaseDetail!: () => void;
  const amendedDetail = new Promise<void>((resolve) => {
    releaseDetail = resolve;
  });
  const reviews: unknown[] = [];
  const closures: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      switch (url) {
        case "/api/triage":
          return Response.json([report]);
        case "/api/triage/report":
          if (report.version > 1) await amendedDetail;
          return Response.json(report);
        case "/api/triage/report/versions":
          return Response.json([report, original]);
        case "/api/triage/report/review":
          reviews.push(JSON.parse(String(options?.body)));
          report = {
            ...report,
            reviewedVersion: 2,
            reviewedAttachmentIds: ["video"],
          };
          return Response.json(report);
        case "/api/triage/report/follow-up":
          closures.push(JSON.parse(String(options?.body)));
          report = { ...report, followUpOutcome: "Draft closure" };
          return Response.json(report);
        default:
          throw new Error(`Unexpected URL: ${url}`);
      }
    }),
  );

  render(
    <AppRoot>
      <Triage session={session} />
    </AppRoot>,
  );
  await screen.findByText("Current report and available media reviewed.");
  fireEvent.change(screen.getByLabelText("Flag reason"), {
    target: { value: "Draft flag" },
  });
  fireEvent.change(screen.getByLabelText("Follow-up outcome"), {
    target: { value: "Draft closure" },
  });

  report = {
    ...report,
    version: 2,
    observations: "Corrected visit notes",
    attachments: [{ ...report.attachments[0], status: "ready" }],
    history: [
      {
        kind: "outreach-recorded",
        actor: "colleague",
        occurredAt: "2026-12-09T10:00:00Z",
        outcome: "Called the patient",
      },
    ],
  };
  act(() => stream.dispatchEvent(new Event("invalidate")));
  await screen.findByText(
    "A newer report version is available. Refreshing report…",
  );
  const close = screen.getByRole<HTMLButtonElement>("button", {
    name: "Complete follow-up",
  });
  expect(close.disabled).toBe(true);
  releaseDetail();
  await screen.findByText("Corrected visit notes");
  await screen.findByText("New amended version 2 needs review.");
  await screen.findByText("New video is ready to review.");
  expect(
    (screen.getByLabelText("Flag reason") as HTMLTextAreaElement).value,
  ).toBe("Draft flag");
  expect(
    (screen.getByLabelText("Follow-up outcome") as HTMLTextAreaElement).value,
  ).toBe("Draft closure");
  expect(close.disabled).toBe(true);

  fireEvent.click(screen.getByText("Version history"));
  const older = await screen.findByText("Version 1 (read only)");
  fireEvent.click(older);
  expect(within(older.parentElement!).getByText("Visit notes")).toBeTruthy();
  fireEvent.click(screen.getByText("Case action and follow-up history"));
  await screen.findByText(/colleague/);
  await screen.findByText("Called the patient");

  fireEvent.click(screen.getByRole("button", { name: "Mark reviewed" }));
  await waitFor(() => expect(close.disabled).toBe(false));
  expect(reviews).toEqual([{ version: 2, readyAttachmentIds: ["video"] }]);
  fireEvent.click(close);
  await screen.findByText("Follow-up complete: Draft closure");
  expect(closures).toEqual([{ version: 2, outcome: "Draft closure" }]);
});

it("filters the queue and sends the displayed claim as the expected assignee", async () => {
  mockStream();
  let report = { ...original, flagReason: "Call today" };
  const other = {
    ...original,
    id: "another",
    patientName: "Another Patient",
    reviewedVersion: null,
  };
  const claims: unknown[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      switch (url) {
        case "/api/triage":
          return Response.json([report, other]);
        case "/api/triage/report":
          return Response.json(report);
        case "/api/triage/another":
          return Response.json(other);
        case "/api/office/staff":
          return Response.json([
            {
              id: session.user.id,
              username: session.user.username,
              active: true,
              role: "triager",
            },
            {
              id: "other",
              username: "Colleague",
              active: true,
              role: "triager",
            },
            {
              id: "inactive",
              username: "Inactive staff",
              active: false,
              role: "triager",
            },
            {
              id: "provider",
              username: "Provider",
              active: true,
              role: "provider",
            },
          ]);
        case "/api/triage/report/claim": {
          expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe(
            "csrf",
          );
          const body = JSON.parse(String(options?.body));
          claims.push(body);
          report = {
            ...report,
            assigneeId: body.assigneeId,
            assigneeUsername:
              body.assigneeId === "other"
                ? "Colleague"
                : body.assigneeId && "demo",
          };
          return Response.json(report);
        }
        default:
          throw new Error(`Unexpected URL: ${url}`);
      }
    }),
  );
  render(
    <AppRoot>
      <Triage session={session} />
    </AppRoot>,
  );
  await screen.findByRole("button", { name: /Demo Patient/ });
  fireEvent.change(screen.getByLabelText("Queue status"), {
    target: { value: "awaiting-review" },
  });
  expect(screen.queryByRole("button", { name: /Demo Patient/ })).toBeNull();
  fireEvent.change(screen.getByLabelText("Queue status"), {
    target: { value: "high-risk" },
  });
  expect(screen.queryByRole("button", { name: /Another Patient/ })).toBeNull();
  fireEvent.click(await screen.findByRole("button", { name: "Claim case" }));
  await screen.findByText("Assigned to demo (you)");
  fireEvent.change(screen.getByLabelText("Queue assignment"), {
    target: { value: "mine" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Reassign case" }));
  const select = await screen.findByLabelText("Assign to office staff");
  expect(screen.queryByRole("option", { name: "Provider" })).toBeNull();
  expect(screen.queryByRole("option", { name: "Inactive staff" })).toBeNull();
  fireEvent.change(select, { target: { value: "other" } });
  fireEvent.click(screen.getByRole("button", { name: "Save assignment" }));
  await screen.findByText("No loaded cases match these filters.");
  fireEvent.change(screen.getByLabelText("Queue assignment"), {
    target: { value: "all" },
  });
  const assignment = within(
    await screen.findByRole("region", { name: "Case assignment" }),
  );
  await assignment.findByText("Assigned to Colleague");
  fireEvent.click(assignment.getByRole("button", { name: "Release case" }));
  await assignment.findByText("Unassigned");
  expect(claims).toEqual([
    { assigneeId: session.user.id, expectedAssigneeId: null },
    { assigneeId: "other", expectedAssigneeId: session.user.id },
    { assigneeId: null, expectedAssigneeId: "other" },
  ]);
});

it("pins the chosen case and its draft through an arrival and filters, and focuses explicit selections", async () => {
  const { stream } = mockStream();
  const arrived = {
    ...original,
    id: "new",
    patientName: "New Patient",
    flagReason: "Call today",
  };
  let queue = [original];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === "/api/triage") return Response.json(queue);
      if (url === "/api/triage/report") return Response.json(original);
      if (url === "/api/triage/new") return Response.json(arrived);
      throw new Error(`Unexpected URL: ${url}`);
    }),
  );
  render(
    <AppRoot>
      <Triage session={session} />
    </AppRoot>,
  );
  const active = await screen.findByRole("region", {
    name: "Active case: Demo Patient",
  });
  fireEvent.change(await within(active).findByLabelText("Flag reason"), {
    target: { value: "Draft reason" },
  });
  queue = [arrived, original];
  act(() => stream.dispatchEvent(new Event("invalidate")));
  await screen.findByRole("button", { name: /New Patient/ });
  fireEvent.change(screen.getByLabelText("Queue status"), {
    target: { value: "high-risk" },
  });
  expect(screen.queryByRole("button", { name: /Demo Patient/ })).toBeNull();
  expect(
    screen.getByRole("region", { name: "Active case: Demo Patient" }),
  ).toBe(active);
  expect(
    within(active).getByLabelText<HTMLTextAreaElement>("Flag reason").value,
  ).toBe("Draft reason");
  fireEvent.click(screen.getByRole("button", { name: /New Patient/ }));
  expect(document.activeElement).toBe(
    screen.getByRole("region", { name: "Active case: New Patient" }),
  );
});

it("blocks closure for pending or unavailable media until its reason is saved", async () => {
  const { stream } = mockStream();
  let report = original;
  let attempts = 0;
  const close = vi.fn();
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === "/api/triage") return Response.json([report]);
      if (url === "/api/triage/report") return Response.json(report);
      if (url === "/api/triage/report/dispose-media") {
        attempts += 1;
        if (attempts === 1)
          return Response.json({ detail: "Try saving again" }, { status: 409 });
        report = {
          ...report,
          attachments: [
            {
              ...report.attachments[0],
              dispositionReason: "Provider could not recover file",
            },
          ],
        };
        return Response.json(report);
      }
      if (url === "/api/triage/report/follow-up") {
        close();
        report = { ...report, followUpOutcome: "Called the patient" };
        return Response.json(report);
      }
      throw new Error(`Unexpected URL: ${url}`);
    }),
  );
  render(
    <AppRoot>
      <Triage session={session} />
    </AppRoot>,
  );
  const closure = await screen.findByRole<HTMLButtonElement>("button", {
    name: "Complete follow-up",
  });
  fireEvent.change(screen.getByLabelText("Follow-up outcome"), {
    target: { value: "Called the patient" },
  });
  expect(closure.disabled).toBe(true);
  expect(
    screen.getByText("Wait for uploads or previews to finish."),
  ).toBeTruthy();
  report = {
    ...report,
    attachments: [{ ...report.attachments[0], status: "failed" }],
  };
  act(() => stream.dispatchEvent(new Event("invalidate")));
  await screen.findByText("Save a reason for each unavailable attachment.");
  expect(closure.disabled).toBe(true);
  const reason = screen.getByLabelText("Unavailability reason");
  const form = within(reason.closest("form")!);
  fireEvent.change(reason, {
    target: { value: "Provider could not recover file" },
  });
  fireEvent.click(form.getByRole("button", { name: "Save reason" }));
  expect((await form.findByRole("alert")).textContent).toBe("Try saving again");
  expect(close).not.toHaveBeenCalled();
  fireEvent.click(form.getByRole("button", { name: "Save reason" }));
  await screen.findByText(
    "Saved unavailability reason: Provider could not recover file",
  );
  await waitFor(() => expect(closure.disabled).toBe(false));
  fireEvent.click(closure);
  await screen.findByText("Follow-up complete: Called the patient");
  expect(close).toHaveBeenCalledTimes(1);
});

it("loads the next queue page without rereading or duplicating existing cases", async () => {
  mockStream();
  const firstPage = [
    original,
    ...Array.from({ length: 49 }, (_, index) => ({
      ...original,
      id: `case-${index}`,
      patientName: `Patient ${index}`,
    })),
  ];
  const next = { ...original, id: "next", patientName: "Next patient" };
  const requests: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === "/api/triage/report") return Response.json(original);
      requests.push(url);
      if (url === "/api/triage") return Response.json(firstPage);
      if (url === "/api/triage?offset=50&limit=50")
        return Response.json([original, next]);
      throw new Error(`Unexpected URL: ${url}`);
    }),
  );
  render(
    <AppRoot>
      <Triage session={session} />
    </AppRoot>,
  );
  await screen.findByText(
    "Filters and priority order apply to loaded cases only.",
  );
  fireEvent.click(screen.getByRole("button", { name: "Load more cases" }));
  await screen.findByRole("button", { name: /Next patient/ });
  expect(screen.getAllByRole("button", { name: /Demo Patient/ })).toHaveLength(
    1,
  );
  expect(requests).toEqual(["/api/triage", "/api/triage?offset=50&limit=50"]);
});

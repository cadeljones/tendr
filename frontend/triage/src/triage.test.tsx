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
  await screen.findByText("No cases match these filters.");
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

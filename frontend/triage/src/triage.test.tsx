// @vitest-environment jsdom
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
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

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("refetches on invalidate and reconnect, keeps notes, and reviews the new ready-media snapshot", async () => {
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

  let report: Report = {
    id: "report",
    version: 1,
    patientName: "Demo Patient",
    observations: "Visit notes",
    vitals: { pulse: 70, bloodPressure: "120/80" },
    attachments: [{ id: "video", filename: "visit.mp4", status: "pending" }],
    reviewedVersion: 1,
    reviewedAttachmentIds: [],
    flagReason: null,
    lastOutreach: null,
    followUpOutcome: null,
  };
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

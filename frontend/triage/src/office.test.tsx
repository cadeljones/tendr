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
import type { OfficePatient, Session, Staff } from "@tendr/shared/api";
import { AppRoot } from "@tendr/shared/ui";
import { OfficeSettings } from "./office";

const session: Session = {
  user: { id: "triager", role: "triager", username: "Office Admin" },
  csrfToken: "csrf",
  setupRequired: false,
};

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("shows issued passwords only until dismissal and creates office patients", async () => {
  const revoked: Staff = {
    id: "revoked",
    username: "Revoked Provider",
    active: false,
    role: "provider",
  };
  let staff: Staff[] = [{ ...session.user, active: true }, revoked];
  let patient: OfficePatient | undefined;
  const writes: { url: string; body: unknown }[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      const method = options?.method;
      expect(options?.credentials).toBe("same-origin");
      if (method === "POST") {
        expect(new Headers(options?.headers).get("X-CSRF-Token")).toBe("csrf");
        writes.push({ url, body: JSON.parse(String(options?.body)) });
      }
      switch (url) {
        case "/api/office/staff": {
          if (method === "GET") return Response.json(staff);
          const account: Staff = {
            id: "new",
            username: "new-provider",
            active: true,
            role: "provider",
          };
          staff = [...staff, account];
          return Response.json({
            ...account,
            temporaryPassword: "issued-test-password",
          });
        }
        case "/api/office/staff/new/reset":
          return Response.json({ temporaryPassword: "reset-test-password" });
        case "/api/office/staff/new/revoke":
          staff = staff.map((account) =>
            account.id === "new" ? { ...account, active: false } : account,
          );
          return new Response(null, { status: 204 });
        case "/api/office/patients":
          if (method === "GET") return Response.json(patient ? [patient] : []);
          patient = { id: "patient", name: "New Patient" };
          return Response.json(patient);
        default:
          throw new Error(`Unexpected URL: ${url}`);
      }
    }),
  );

  render(
    <AppRoot>
      <OfficeSettings session={session} />
    </AppRoot>,
  );
  fireEvent.change(screen.getByLabelText("Username"), {
    target: { value: "new-provider" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Create account" }));
  await screen.findByText("issued-test-password");
  expect(document.activeElement).toBe(
    screen.getByRole("heading", { name: "One-time password for new-provider" }),
  );
  expect(screen.getByText(/expires after 24 hours/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Dismiss password" }));
  expect(screen.queryByText("issued-test-password")).toBeNull();
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Reset password for new-provider",
    }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Confirm reset" }));
  await screen.findByText("reset-test-password");
  fireEvent.click(screen.getByRole("button", { name: "Dismiss password" }));
  expect(screen.queryByText("reset-test-password")).toBeNull();

  fireEvent.change(screen.getByLabelText("Patient name"), {
    target: { value: "New Patient" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Create patient" }));
  await screen.findByText("Created patient New Patient.");
  const directory = within(
    screen.getByRole("region", { name: "Office patients" }),
  );
  await directory.findByText("New Patient");
  expect(directory.queryByRole("checkbox")).toBeNull();
  await waitFor(() =>
    expect(
      screen
        .getByRole<HTMLButtonElement>("button", { name: "Revoke new-provider" })
        .matches(":disabled"),
    ).toBe(false),
  );
  fireEvent.click(screen.getByRole("button", { name: "Revoke new-provider" }));
  expect(document.activeElement).toBe(
    screen.getByRole("button", { name: "Cancel" }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Confirm revoke" }));
  await screen.findByText("Revoked new-provider.");
  expect(writes).toEqual([
    {
      url: "/api/office/staff",
      body: { username: "new-provider", role: "provider" },
    },
    { url: "/api/office/staff/new/reset", body: {} },
    { url: "/api/office/patients", body: { name: "New Patient" } },
    { url: "/api/office/staff/new/revoke", body: {} },
  ]);
});

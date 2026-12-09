// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { Session } from "./api";
import { AppRoot, Shell } from "./ui";

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

it("gates a temporary session until password setup and uses the rotated CSRF token when signing out", async () => {
  const temporary: Session = {
    user: { id: "user", role: "provider", username: "demo" },
    setupRequired: true,
    csrfToken: "temporary-csrf",
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, options?: RequestInit) => {
      const headers = new Headers(options?.headers);
      expect(options?.credentials).toBe("same-origin");
      switch (url) {
        case "/api/auth/session":
          return new Response(null, { status: 401 });
        case "/api/health":
          return Response.json({ status: "ok" });
        case "/api/auth/login":
          expect(headers.has("X-CSRF-Token")).toBe(false);
          expect(JSON.parse(String(options?.body))).toEqual({
            username: "demo",
            password: "temporary",
          });
          return Response.json(temporary);
        case "/api/auth/password":
          expect(headers.get("X-CSRF-Token")).toBe("temporary-csrf");
          expect(JSON.parse(String(options?.body))).toEqual({
            password: "a permanent password",
          });
          return Response.json({
            ...temporary,
            setupRequired: false,
            csrfToken: "rotated-csrf",
          });
        case "/api/auth/logout":
          expect(headers.get("X-CSRF-Token")).toBe("rotated-csrf");
          return new Response(null, { status: 204 });
        default:
          throw new Error(`Unexpected URL: ${url}`);
      }
    }),
  );

  render(
    <AppRoot>
      <Shell role="provider">{() => <p>Provider workspace</p>}</Shell>
    </AppRoot>,
  );
  fireEvent.change(await screen.findByLabelText("Username"), {
    target: { value: "demo" },
  });
  fireEvent.change(screen.getByLabelText("Password"), {
    target: { value: "temporary" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
  const password = await screen.findByLabelText("New password");
  expect(document.activeElement).toBe(password);
  expect(screen.queryByText("Provider workspace")).toBeNull();
  fireEvent.change(password, { target: { value: "a permanent password" } });
  fireEvent.change(screen.getByLabelText("Confirm permanent password"), {
    target: { value: "a different password" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Set password" }));
  expect(screen.getByRole("alert").textContent).toBe(
    "The passwords don’t match.",
  );
  fireEvent.change(screen.getByLabelText("Confirm permanent password"), {
    target: { value: "a permanent password" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Set password" }));
  await screen.findByText("Provider workspace");
  fireEvent.click(screen.getByRole("button", { name: "Sign out" }));
  await screen.findByRole("button", { name: "Sign in" });
  expect(screen.queryByText("Provider workspace")).toBeNull();
});

it("lets a provider complete first setup in triage before linking to the correct app", async () => {
  const temporary: Session = {
    user: { id: "user", role: "provider", username: "demo" },
    setupRequired: true,
    csrfToken: "temporary-csrf",
  };
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === "/api/auth/session") return Response.json(temporary);
      if (url === "/api/auth/password")
        return Response.json({ ...temporary, setupRequired: false });
      throw new Error(`Unexpected URL: ${url}`);
    }),
  );
  render(
    <AppRoot>
      <Shell role="triager">{() => <p>Triage workspace</p>}</Shell>
    </AppRoot>,
  );
  const password = await screen.findByLabelText("New password");
  expect(screen.queryByRole("link")).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Show passwords" }));
  expect(password.getAttribute("type")).toBe("text");
  fireEvent.change(password, { target: { value: "a permanent password" } });
  fireEvent.change(screen.getByLabelText("Confirm permanent password"), {
    target: { value: "a permanent password" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Set password" }));
  const link = await screen.findByRole("link", {
    name: "Open the Provider app",
  });
  expect(link.getAttribute("href")).toBe("/provider/");
  expect(screen.queryByText("Triage workspace")).toBeNull();
});

it("explains that an expired setup session needs a new temporary password", async () => {
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string) => {
      if (url === "/api/auth/session")
        return Response.json({
          user: { id: "user", role: "triager", username: "demo" },
          setupRequired: true,
          csrfToken: "expired-csrf",
        });
      if (url === "/api/auth/password")
        return new Response(null, { status: 401 });
      if (url === "/api/health") return Response.json({});
      throw new Error(`Unexpected URL: ${url}`);
    }),
  );
  render(
    <AppRoot>
      <Shell role="triager">{() => <p>Triage workspace</p>}</Shell>
    </AppRoot>,
  );
  fireEvent.change(await screen.findByLabelText("New password"), {
    target: { value: "a permanent password" },
  });
  fireEvent.change(screen.getByLabelText("Confirm permanent password"), {
    target: { value: "a permanent password" },
  });
  fireEvent.click(screen.getByRole("button", { name: "Set password" }));
  expect((await screen.findByRole("alert")).textContent).toContain(
    "Ask your office for a new temporary password",
  );
  expect(document.activeElement).toBe(screen.getByLabelText("Username"));
});

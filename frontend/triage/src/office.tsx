import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useLayoutEffect, useRef, useState } from "react";
import { api } from "@tendr/shared/api";
import type { Session } from "@tendr/shared/api";
import { Button, ErrorNotice, Panel } from "@tendr/shared/ui";
import { staffKey } from "./case-details";

type Credential = { username: string; temporaryPassword: string };
type OfficeResult = string | Credential;

export function OfficeSettings({ session }: { session: Session }) {
  const client = useQueryClient();
  const staff = useQuery({
    queryKey: staffKey(session),
    queryFn: api.officeStaff,
  });
  const patients = useQuery({
    queryKey: ["triage", "office-patients", session.user.id],
    queryFn: api.officePatients,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<{ target: string; failure: unknown }>();
  const [notice, setNotice] = useState("");
  const [credential, setCredential] = useState<Credential | null>(null);
  const [username, setUsername] = useState("");
  const [patientName, setPatientName] = useState("");
  const [confirmation, setConfirmation] = useState<{
    id: string;
    operation: "reset" | "revoke";
  }>();
  const csrf = session.csrfToken;
  const settingsHeading = useRef<HTMLHeadingElement>(null);
  const credentialHeading = useRef<HTMLHeadingElement>(null);
  const cancelButton = useRef<HTMLButtonElement>(null);
  const returnFocus = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    if (credential) credentialHeading.current?.focus();
    else if (confirmation && !busy) cancelButton.current?.focus();
    else if (!busy && returnFocus.current) {
      if (returnFocus.current.isConnected) returnFocus.current.focus();
      else
        (
          document.getElementById(returnFocus.current.id) ??
          settingsHeading.current
        )?.focus();
      returnFocus.current = null;
    }
  }, [busy, confirmation, credential]);

  async function submit(
    target: string,
    operation: () => Promise<OfficeResult>,
  ) {
    if (busy || credential) return;
    setBusy(true);
    setError(undefined);
    setNotice("");
    try {
      const result = await operation();
      if (typeof result === "string") setNotice(result);
      else setCredential(result);
    } catch (failure) {
      setError({ target, failure });
    } finally {
      await client.invalidateQueries({ queryKey: ["triage"] });
      setBusy(false);
    }
  }

  function formError(target: string) {
    return error?.target === target ? error.failure : null;
  }

  return (
    <Panel className="grid gap-4">
      <h2 ref={settingsHeading} tabIndex={-1} className="text-xl font-semibold">
        Office settings
      </h2>
      {notice && <p role="status">{notice}</p>}
      {credential && (
        <section
          className="grid justify-items-start gap-2 rounded-lg bg-teal-50 p-3"
          aria-label="New sign-in credential"
        >
          <div role="status" className="grid gap-1">
            <h3 ref={credentialHeading} tabIndex={-1} className="font-semibold">
              One-time password for {credential.username}
            </h3>
            <p>
              Share it securely with the account holder. It works once, expires
              after 24 hours, and won’t be shown again after dismissal.
            </p>
            <code className="break-all font-semibold">
              {credential.temporaryPassword}
            </code>
          </div>
          <Button variant="secondary" onClick={() => setCredential(null)}>
            I’ve shared it — hide password
          </Button>
        </section>
      )}
      <fieldset
        disabled={busy || !!credential}
        className="grid min-w-0 gap-5 lg:grid-cols-2"
      >
        <legend className="sr-only">Manage office accounts and patients</legend>
        <section
          className="grid content-start gap-3"
          aria-label="Office accounts"
        >
          <h3 className="font-semibold">Accounts</h3>
          <form
            className="grid gap-2 rounded-lg bg-slate-50 p-3"
            onSubmit={(event) => {
              event.preventDefault();
              const name = username.trim();
              const role = new FormData(event.currentTarget).get("role");
              if (!name || (role !== "provider" && role !== "triager")) return;
              returnFocus.current = event.currentTarget.querySelector(
                'button[type="submit"]',
              );
              void submit("create", async () => {
                const account = await api.createStaff(
                  { username: name, role },
                  csrf,
                );
                setUsername("");
                return {
                  username: account.username,
                  temporaryPassword: account.temporaryPassword,
                };
              });
            }}
          >
            <label>
              Username
              <input
                required
                maxLength={100}
                autoComplete="off"
                value={username}
                onChange={(event) => setUsername(event.target.value)}
              />
            </label>
            <label>
              Role
              <select name="role">
                <option value="provider">Provider</option>
                <option value="triager">Office staff</option>
              </select>
            </label>
            <ErrorNotice error={formError("create")} />
            <Button type="submit" className="justify-self-start">
              Create account
            </Button>
          </form>
          <ErrorNotice error={staff.error} />
          {staff.isPending && <p role="status">Loading accounts…</p>}
          {staff.data?.length === 0 && <p>No accounts found.</p>}
          {staff.data && (
            <ul className="grid gap-2">
              {staff.data.map((account) => (
                <li
                  key={account.id}
                  className="grid gap-2 border-t border-slate-200 pt-2"
                >
                  <p className="break-words">
                    <strong>{account.username}</strong> ·{" "}
                    {account.role === "triager" ? "Office staff" : "Provider"} ·{" "}
                    {account.active ? "Active" : "Revoked"}
                  </p>
                  {account.id === session.user.id && (
                    <p className="text-sm text-slate-600">
                      Ask another office staff member to reset or revoke your
                      account.
                    </p>
                  )}
                  {account.active &&
                    account.id !== session.user.id &&
                    (confirmation?.id === account.id ? (
                      <div className="grid gap-2">
                        <p role="status">
                          {confirmation.operation === "reset"
                            ? "Reset this password and revoke existing sessions?"
                            : "Revoke this account’s access?"}
                        </p>
                        <ErrorNotice
                          error={formError(
                            `${account.id}:${confirmation.operation}`,
                          )}
                        />
                        <div className="flex flex-wrap gap-2">
                          <Button
                            variant={
                              confirmation.operation === "revoke"
                                ? "danger"
                                : "primary"
                            }
                            onClick={() => {
                              const operation = confirmation.operation;
                              void submit(
                                `${account.id}:${operation}`,
                                async () => {
                                  if (operation === "reset") {
                                    const result = await api.resetStaff(
                                      account.id,
                                      csrf,
                                    );
                                    setConfirmation(undefined);
                                    return {
                                      username: account.username,
                                      temporaryPassword:
                                        result.temporaryPassword,
                                    };
                                  }
                                  await api.revokeStaff(account.id, csrf);
                                  setConfirmation(undefined);
                                  return `Revoked ${account.username}.`;
                                },
                              );
                            }}
                          >
                            {confirmation.operation === "reset"
                              ? "Confirm reset"
                              : "Confirm revoke"}
                          </Button>
                          <Button
                            ref={cancelButton}
                            variant="secondary"
                            onClick={() => {
                              setError(undefined);
                              setConfirmation(undefined);
                            }}
                          >
                            Cancel
                          </Button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex flex-wrap gap-2">
                        <Button
                          variant="secondary"
                          id={`account-reset-${account.id}`}
                          aria-label={`Reset password for ${account.username}`}
                          onClick={(event) => {
                            returnFocus.current = event.currentTarget;
                            setError(undefined);
                            setConfirmation({
                              id: account.id,
                              operation: "reset",
                            });
                          }}
                        >
                          Reset password
                        </Button>
                        <Button
                          variant="danger"
                          id={`account-revoke-${account.id}`}
                          aria-label={`Revoke ${account.username}`}
                          onClick={(event) => {
                            returnFocus.current = event.currentTarget;
                            setError(undefined);
                            setConfirmation({
                              id: account.id,
                              operation: "revoke",
                            });
                          }}
                        >
                          Revoke
                        </Button>
                      </div>
                    ))}
                </li>
              ))}
            </ul>
          )}
        </section>
        <section
          className="grid content-start gap-3"
          aria-label="Office patients"
        >
          <h3 className="font-semibold">Patients</h3>
          <p className="text-sm text-slate-600">
            All providers in this office can submit reports for these patients.
          </p>
          <form
            className="grid gap-2 rounded-lg bg-slate-50 p-3"
            onSubmit={(event) => {
              event.preventDefault();
              const name = patientName.trim();
              if (name)
                void submit("patient", async () => {
                  const patient = await api.createPatient({ name }, csrf);
                  setPatientName("");
                  return `Created patient ${patient.name}.`;
                });
            }}
          >
            <label>
              Patient name
              <input
                required
                maxLength={200}
                autoComplete="off"
                value={patientName}
                onChange={(event) => setPatientName(event.target.value)}
              />
            </label>
            <ErrorNotice error={formError("patient")} />
            <Button type="submit" className="justify-self-start">
              Create patient
            </Button>
          </form>
          <ErrorNotice error={patients.error} />
          {patients.isPending && <p role="status">Loading patients…</p>}
          {patients.data?.length === 0 && <p>No patients found.</p>}
          {patients.data && (
            <ul className="grid gap-2">
              {patients.data.map((patient) => (
                <li
                  key={patient.id}
                  className="grid gap-2 border-t border-slate-200 pt-2"
                >
                  <span className="break-words font-semibold">
                    {patient.name}
                  </span>
                </li>
              ))}
            </ul>
          )}
        </section>
      </fieldset>
    </Panel>
  );
}

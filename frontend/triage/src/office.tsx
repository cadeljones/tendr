import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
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
  const [error, setError] = useState<unknown>(null);
  const [notice, setNotice] = useState("");
  const [credential, setCredential] = useState<Credential | null>(null);
  const [username, setUsername] = useState("");
  const [patientName, setPatientName] = useState("");
  const [confirmation, setConfirmation] = useState<{
    id: string;
    operation: "reset" | "revoke";
  }>();
  const activeProviders = staff.data?.filter(
    ({ active, role }) => active && role === "provider",
  );
  const csrf = session.csrfToken;

  async function submit(operation: () => Promise<OfficeResult>) {
    if (busy || credential) return;
    setBusy(true);
    setError(null);
    setNotice("");
    try {
      const result = await operation();
      if (typeof result === "string") setNotice(result);
      else setCredential(result);
    } catch (failure) {
      setError(failure);
    } finally {
      await client.invalidateQueries({ queryKey: ["triage"] });
      setBusy(false);
    }
  }

  return (
    <Panel className="grid gap-4">
      <h2 className="text-xl font-semibold">Office settings</h2>
      <ErrorNotice error={error} />
      {notice && <p role="status">{notice}</p>}
      {credential && (
        <section
          className="grid justify-items-start gap-2 rounded-lg bg-teal-50 p-3"
          aria-label="New sign-in credential"
        >
          <div role="status" className="grid gap-1">
            <h3 className="font-semibold">
              One-time password for {credential.username}
            </h3>
            <p>
              Share it securely with the account holder. It won’t be shown again
              after dismissal.
            </p>
            <code className="break-all font-semibold">
              {credential.temporaryPassword}
            </code>
          </div>
          <Button variant="secondary" onClick={() => setCredential(null)}>
            Dismiss password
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
              void submit(async () => {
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
                        <p>
                          {confirmation.operation === "reset"
                            ? "Reset this password and revoke existing sessions?"
                            : "Revoke this account’s access?"}
                        </p>
                        <div className="flex flex-wrap gap-2">
                          <Button
                            onClick={() => {
                              const operation = confirmation.operation;
                              setConfirmation(undefined);
                              void submit(async () => {
                                if (operation === "reset") {
                                  const result = await api.resetStaff(
                                    account.id,
                                    csrf,
                                  );
                                  return {
                                    username: account.username,
                                    temporaryPassword: result.temporaryPassword,
                                  };
                                }
                                await api.revokeStaff(account.id, csrf);
                                return `Revoked ${account.username}.`;
                              });
                            }}
                          >
                            {confirmation.operation === "reset"
                              ? "Confirm reset"
                              : "Confirm revoke"}
                          </Button>
                          <Button
                            variant="secondary"
                            onClick={() => setConfirmation(undefined)}
                          >
                            Cancel
                          </Button>
                        </div>
                      </div>
                    ) : (
                      <div className="flex flex-wrap gap-2">
                        <Button
                          variant="secondary"
                          aria-label={`Reset password for ${account.username}`}
                          onClick={() =>
                            setConfirmation({
                              id: account.id,
                              operation: "reset",
                            })
                          }
                        >
                          Reset password
                        </Button>
                        <Button
                          variant="secondary"
                          aria-label={`Revoke ${account.username}`}
                          onClick={() =>
                            setConfirmation({
                              id: account.id,
                              operation: "revoke",
                            })
                          }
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
          <form
            className="grid gap-2 rounded-lg bg-slate-50 p-3"
            onSubmit={(event) => {
              event.preventDefault();
              const name = patientName.trim();
              if (name)
                void submit(async () => {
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
                  <h4 className="break-words font-semibold">{patient.name}</h4>
                  {activeProviders && (
                    <form
                      key={JSON.stringify([
                        patient.providerIds,
                        activeProviders.map(({ id }) => id),
                      ])}
                      onSubmit={(event) => {
                        event.preventDefault();
                        const selected = new FormData(
                          event.currentTarget,
                        ).getAll("provider");
                        const providerIds = activeProviders
                          .filter(({ id }) => selected.includes(id))
                          .map(({ id }) => id);
                        void submit(async () => {
                          await api.assignPatient(
                            patient.id,
                            { providerIds },
                            csrf,
                          );
                          return `Updated providers for ${patient.name}.`;
                        });
                      }}
                    >
                      <fieldset className="grid gap-2">
                        <legend className="text-sm font-medium">
                          Active providers for {patient.name}
                        </legend>
                        {activeProviders.length === 0 && (
                          <p className="text-sm">No active providers.</p>
                        )}
                        {activeProviders.map(({ id, username }) => (
                          <label
                            key={id}
                            className="flex items-center gap-2 font-normal"
                          >
                            <input
                              className="w-auto"
                              type="checkbox"
                              name="provider"
                              value={id}
                              defaultChecked={patient.providerIds.includes(id)}
                            />{" "}
                            {username}
                          </label>
                        ))}
                        <Button
                          type="submit"
                          variant="secondary"
                          className="justify-self-start"
                          aria-label={`Save providers for ${patient.name}`}
                        >
                          Save providers
                        </Button>
                      </fieldset>
                    </form>
                  )}
                </li>
              ))}
            </ul>
          )}
        </section>
      </fieldset>
    </Panel>
  );
}

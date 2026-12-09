import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@tendr/shared/api";
import type { Report, Session } from "@tendr/shared/api";
import { Button, ErrorNotice } from "@tendr/shared/ui";

export const staffKey = (session: Session) => [
  "triage",
  "office-staff",
  session.user.id,
];

export function CaseAssignment({
  report,
  session,
}: {
  report: Report;
  session: Session;
}) {
  const client = useQueryClient();
  const [showStaff, setShowStaff] = useState(false);
  const staff = useQuery({
    queryKey: staffKey(session),
    queryFn: api.officeStaff,
    enabled: showStaff,
  });
  const owner = report.assigneeId ?? null;
  const mine = owner === session.user.id;
  const claim = useMutation({
    mutationFn: ({
      assigneeId,
    }: {
      assigneeId: string | null;
      fromForm?: boolean;
    }) =>
      api.claim(
        report.id,
        { assigneeId, expectedAssigneeId: owner },
        session.csrfToken,
      ),
    onSettled: () => client.invalidateQueries({ queryKey: ["triage"] }),
  });
  const choices = staff.data?.filter(
    (account) =>
      account.active && account.role === "triager" && account.id !== owner,
  );

  return (
    <section className="grid gap-2" aria-label="Case assignment">
      <p role="status">
        {owner
          ? `Assigned to ${report.assigneeUsername ?? "office staff"}${mine ? " (you)" : ""}`
          : "Unassigned"}
      </p>
      {!claim.variables?.fromForm && <ErrorNotice error={claim.error} />}
      <div className="flex flex-wrap gap-2">
        {!mine && (
          <Button
            variant="secondary"
            disabled={claim.isPending}
            onClick={() => claim.mutate({ assigneeId: session.user.id })}
          >
            {owner ? "Reassign to me" : "Claim case"}
          </Button>
        )}
        {owner && (
          <Button
            variant="secondary"
            disabled={claim.isPending}
            onClick={() => claim.mutate({ assigneeId: null })}
          >
            Release case
          </Button>
        )}
        <Button
          variant="secondary"
          aria-expanded={showStaff}
          onClick={() => setShowStaff(!showStaff)}
        >
          {owner ? "Reassign case" : "Assign case"}
        </Button>
      </div>
      {showStaff && (
        <>
          <ErrorNotice error={staff.error} />
          {staff.isPending && <p role="status">Loading office staff…</p>}
          {choices?.length === 0 && <p>No eligible office staff to assign.</p>}
          {!!choices?.length && (
            <form
              key={owner}
              className="grid gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                const assigneeId = new FormData(event.currentTarget).get(
                  "assignee",
                );
                if (
                  typeof assigneeId === "string" &&
                  choices.some(({ id }) => id === assigneeId)
                )
                  claim.mutate({ assigneeId, fromForm: true });
              }}
            >
              <label>
                Assign to office staff
                <select
                  name="assignee"
                  required
                  defaultValue=""
                  disabled={claim.isPending}
                >
                  <option value="" disabled>
                    Select staff member
                  </option>
                  {choices.map(({ id, username }) => (
                    <option key={id} value={id}>
                      {username}
                    </option>
                  ))}
                </select>
              </label>
              {claim.variables?.fromForm && <ErrorNotice error={claim.error} />}
              <Button
                variant="secondary"
                type="submit"
                className="justify-self-start"
                disabled={claim.isPending}
              >
                Save assignment
              </Button>
            </form>
          )}
        </>
      )}
    </section>
  );
}

export function VersionHistory({ report }: { report: Report }) {
  const [open, setOpen] = useState(false);
  const versions = useQuery({
    queryKey: ["triage", "versions", report.id],
    queryFn: () => api.triageVersions(report.id),
    enabled: open,
  });
  const previous = versions.data
    ?.filter(({ version }) => version < report.version)
    .sort((left, right) => right.version - left.version);

  return (
    <details
      onToggle={(event) => {
        if (event.target === event.currentTarget)
          setOpen(event.currentTarget.open);
      }}
      className="rounded-lg bg-slate-50 p-3"
    >
      <summary className="cursor-pointer font-semibold">
        Version history
      </summary>
      {open && (
        <div className="mt-2 grid gap-2">
          <p>Version {report.version} (current)</p>
          <ErrorNotice error={versions.error} />
          {versions.isPending && <p role="status">Loading version history…</p>}
          {previous?.length === 0 && <p>No earlier versions.</p>}
          {previous?.map((version) => (
            <details
              key={version.version}
              className="rounded-lg border border-slate-200 p-2"
            >
              <summary className="cursor-pointer">
                Version {version.version} (read only)
              </summary>
              <div className="mt-2 grid gap-2">
                <p className="whitespace-pre-wrap break-words">
                  {version.observations}
                </p>
                <p>
                  Pulse: {version.vitals.pulse} · Blood pressure:{" "}
                  {version.vitals.bloodPressure}
                </p>
                {version.attachments.length > 0 && (
                  <ul className="list-disc pl-5">
                    {version.attachments.map(({ id, filename, status }) => (
                      <li key={id} className="break-all">
                        {filename} · {status}
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            </details>
          ))}
        </div>
      )}
    </details>
  );
}

export function CaseHistory({ report }: { report: Report }) {
  const [open, setOpen] = useState(false);
  const history = report.history;
  return (
    <details
      onToggle={(event) => setOpen(event.currentTarget.open)}
      className="rounded-lg bg-slate-50 p-3"
    >
      <summary className="cursor-pointer font-semibold">
        Case action and follow-up history
      </summary>
      {open &&
        (history.length ? (
          <ul className="mt-2 grid gap-2">
            {[...history]
              .sort(
                (left, right) =>
                  Date.parse(right.occurredAt) - Date.parse(left.occurredAt),
              )
              .map((entry, index) => (
                <li
                  key={`${entry.occurredAt}-${index}`}
                  className="break-words border-t border-slate-200 pt-2"
                >
                  <p>
                    <span className="font-medium capitalize">
                      {entry.kind.replace(/[-_]/g, " ")}
                    </span>{" "}
                    · {entry.actor}
                  </p>
                  <time
                    className="text-sm text-slate-600"
                    dateTime={entry.occurredAt}
                  >
                    {new Date(entry.occurredAt).toLocaleString()}
                  </time>
                  {entry.outcome && (
                    <p className="whitespace-pre-wrap">{entry.outcome}</p>
                  )}
                </li>
              ))}
          </ul>
        ) : (
          <p className="mt-2">No recorded case actions.</p>
        ))}
    </details>
  );
}

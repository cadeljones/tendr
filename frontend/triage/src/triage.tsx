import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@tendr/shared/api";
import type { Report, Session, TriageActions } from "@tendr/shared/api";
import {
  Button,
  ErrorNotice,
  LiveStatus,
  Media,
  Panel,
  useLiveUpdates,
} from "@tendr/shared/ui";

const queueKey = ["triage", "queue"];
const reportKey = (id: string) => ["triage", "report", id];

type Notes = {
  flag: string;
  followUp: string;
  dispositions: Record<string, string>;
};
const emptyNotes: Notes = { flag: "", followUp: "", dispositions: {} };

export function Triage({ session }: { session: Session }) {
  const client = useQueryClient();
  const queue = useQuery({ queryKey: queueKey, queryFn: api.triage });
  const live = useLiveUpdates("triage");
  const [selected, setSelected] = useState<string>();
  const [drafts, setDrafts] = useState<Record<string, Notes>>({});
  const selectedId =
    queue.data?.find(({ id }) => id === selected)?.id ?? queue.data?.[0]?.id;

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[2fr_3fr]">
      <Panel className="grid gap-3">
        <h2 className="text-xl font-semibold">Triage queue</h2>
        <LiveStatus state={live} />
        {live === "paused" && (
          <Button
            variant="secondary"
            className="justify-self-start"
            onClick={() =>
              void client.invalidateQueries({ queryKey: ["triage"] })
            }
          >
            Refresh queue
          </Button>
        )}
        <ErrorNotice error={queue.error} />
        {queue.isPending && <p role="status">Loading triage queue…</p>}
        {queue.data?.length === 0 && <p>No reports in the queue yet.</p>}
        <ul className="grid gap-2">
          {queue.data?.map((report) => (
            <li key={report.id}>
              <Button
                variant="secondary"
                aria-pressed={selectedId === report.id}
                className="grid w-full gap-1 text-left aria-pressed:border-teal-800 aria-pressed:bg-teal-50"
                onClick={() => setSelected(report.id)}
              >
                <span>{report.patientName}</span>
                <span className="text-sm font-normal text-slate-600">
                  {report.followUpOutcome
                    ? "Follow-up complete"
                    : report.flagReason
                      ? "High risk"
                      : `Report version ${report.version}`}
                </span>
              </Button>
            </li>
          ))}
        </ul>
      </Panel>
      {selectedId && (
        <CasePanel
          key={selectedId}
          id={selectedId}
          session={session}
          notes={drafts[selectedId] ?? emptyNotes}
          updateNotes={(updater) => {
            setDrafts((previous) => ({
              ...previous,
              [selectedId]: updater(previous[selectedId] ?? emptyNotes),
            }));
          }}
        />
      )}
    </div>
  );
}

type ActionRequest = {
  [Action in keyof TriageActions]: {
    action: Action;
    body: TriageActions[Action];
  };
}[keyof TriageActions];

function CasePanel({
  id,
  session,
  notes,
  updateNotes,
}: {
  id: string;
  session: Session;
  notes: Notes;
  updateNotes: (updater: (notes: Notes) => Notes) => void;
}) {
  const client = useQueryClient();
  const detail = useQuery({
    queryKey: reportKey(id),
    queryFn: () => api.triageReport(id),
  });
  const action = useMutation({
    mutationFn: ({ action, body }: ActionRequest) =>
      api.triageAction(id, action, body, session.csrfToken),
    onSuccess: (report, submitted) => {
      client.setQueryData<Report>(reportKey(id), report);
      updateNotes((previous) => {
        if (
          submitted.action === "flag" &&
          previous.flag.trim() === submitted.body.reason
        )
          return { ...previous, flag: "" };
        if (
          (submitted.action === "follow-up" ||
            submitted.action === "outreach") &&
          previous.followUp.trim() === submitted.body.outcome
        )
          return { ...previous, followUp: "" };
        if (submitted.action === "dispose-media") {
          const { attachmentId, reason } = submitted.body;
          if (previous.dispositions[attachmentId]?.trim() === reason)
            return {
              ...previous,
              dispositions: { ...previous.dispositions, [attachmentId]: "" },
            };
        }
        return previous;
      });
    },
    onSettled: () => {
      void client.invalidateQueries({ queryKey: ["triage"] });
    },
  });

  const report = detail.data;
  if (!report)
    return (
      <Panel>
        <ErrorNotice error={detail.error} />
        {detail.isPending ? (
          <p role="status">Loading report…</p>
        ) : (
          <Button variant="secondary" onClick={() => void detail.refetch()}>
            Retry report
          </Button>
        )}
      </Panel>
    );

  const readyAttachmentIds = report.attachments
    .filter(({ status }) => status === "ready")
    .map(({ id }) => id);
  const isReviewed =
    report.reviewedVersion === report.version &&
    report.reviewedAttachmentIds.length === readyAttachmentIds.length &&
    readyAttachmentIds.every((attachmentId) =>
      report.reviewedAttachmentIds.includes(attachmentId),
    );

  return (
    <Panel className="grid gap-5">
      <div>
        <h2 className="text-xl font-semibold">{report.patientName}</h2>
        <p className="text-sm text-slate-600">
          Report version {report.version}
        </p>
      </div>
      <ErrorNotice error={detail.error} />
      <section className="grid gap-2">
        <h3 className="font-semibold">Observations</h3>
        <p className="whitespace-pre-wrap break-words">{report.observations}</p>
        <dl className="grid grid-cols-2 gap-2 rounded-lg bg-slate-50 p-3">
          <div>
            <dt className="text-sm text-slate-600">Pulse</dt>
            <dd>{report.vitals.pulse}</dd>
          </div>
          <div>
            <dt className="text-sm text-slate-600">Blood pressure</dt>
            <dd>{report.vitals.bloodPressure}</dd>
          </div>
        </dl>
      </section>
      {report.attachments.length > 0 && (
        <section className="grid gap-2">
          <h3 className="font-semibold">Video attachments</h3>
          {report.attachments.map((attachment) => (
            <div key={attachment.id} className="grid gap-2">
              <Media attachment={attachment} />
              {(attachment.status === "failed" ||
                attachment.status === "abandoned") && (
                <details className="rounded-lg bg-slate-50 p-3">
                  <summary className="cursor-pointer">
                    Record why this video won’t be reviewed
                  </summary>
                  <form
                    className="mt-3 grid gap-2"
                    onSubmit={(event) => {
                      event.preventDefault();
                      const reason = notes.dispositions[attachment.id]?.trim();
                      if (reason)
                        action.mutate({
                          action: "dispose-media",
                          body: { attachmentId: attachment.id, reason },
                        });
                    }}
                  >
                    <label>
                      Media disposition reason
                      <textarea
                        rows={2}
                        maxLength={10_000}
                        required
                        value={notes.dispositions[attachment.id] ?? ""}
                        onChange={(event) => {
                          const value = event.target.value;
                          updateNotes((previous) => ({
                            ...previous,
                            dispositions: {
                              ...previous.dispositions,
                              [attachment.id]: value,
                            },
                          }));
                        }}
                      />
                    </label>
                    <Button
                      variant="secondary"
                      type="submit"
                      className="justify-self-start"
                      disabled={action.isPending}
                    >
                      Dispose media
                    </Button>
                  </form>
                </details>
              )}
            </div>
          ))}
        </section>
      )}
      <section className="grid justify-items-start gap-2">
        <p role="status">
          {isReviewed
            ? "Current report and available media reviewed."
            : report.reviewedVersion === report.version
              ? "New video is ready to review."
              : "Report needs review."}
        </p>
        <Button
          disabled={action.isPending || isReviewed}
          onClick={() =>
            action.mutate({
              action: "review",
              body: { version: report.version, readyAttachmentIds },
            })
          }
        >
          Mark reviewed
        </Button>
      </section>
      {action.isError && <ErrorNotice error={action.error} />}
      <form
        className="grid gap-2 border-t border-slate-200 pt-4"
        onSubmit={(event) => {
          event.preventDefault();
          const reason = notes.flag.trim();
          if (reason) action.mutate({ action: "flag", body: { reason } });
        }}
      >
        {report.flagReason && (
          <p className="break-words font-medium text-red-900">
            High risk: {report.flagReason}
          </p>
        )}
        <label>
          Flag reason
          <textarea
            rows={2}
            maxLength={10_000}
            required
            value={notes.flag}
            onChange={(event) => {
              const flag = event.target.value;
              updateNotes((previous) => ({ ...previous, flag }));
            }}
          />
        </label>
        <Button
          variant="secondary"
          type="submit"
          className="justify-self-start"
          disabled={action.isPending}
        >
          Flag high risk
        </Button>
      </form>
      <form
        className="grid gap-2 border-t border-slate-200 pt-4"
        onSubmit={(event) => {
          event.preventDefault();
          const outcome = notes.followUp.trim();
          if (outcome)
            action.mutate({ action: "follow-up", body: { outcome } });
        }}
      >
        {report.lastOutreach && (
          <p className="break-words font-medium">
            Last outreach: {report.lastOutreach}
          </p>
        )}
        {report.followUpOutcome && (
          <p className="break-words font-medium text-teal-900">
            Follow-up complete: {report.followUpOutcome}
          </p>
        )}
        {!isReviewed && (
          <p className="text-sm text-slate-600">
            Review the current report and available video before completing
            follow-up.
          </p>
        )}
        <label>
          Follow-up outcome
          <textarea
            rows={2}
            maxLength={10_000}
            required
            value={notes.followUp}
            onChange={(event) => {
              const followUp = event.target.value;
              updateNotes((previous) => ({ ...previous, followUp }));
            }}
          />
        </label>
        <Button
          type="button"
          variant="secondary"
          className="justify-self-start"
          disabled={action.isPending || !notes.followUp.trim()}
          onClick={() =>
            action.mutate({
              action: "outreach",
              body: { outcome: notes.followUp.trim() },
            })
          }
        >
          Record outreach
        </Button>
        <Button
          type="submit"
          className="justify-self-start"
          disabled={action.isPending || !isReviewed}
        >
          Complete follow-up
        </Button>
      </form>
    </Panel>
  );
}

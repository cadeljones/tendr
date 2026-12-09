import { skipToken, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@tendr/shared/api";
import type { Report, Session } from "@tendr/shared/api";
import { Button, ErrorNotice, Media, Panel } from "@tendr/shared/ui";
import { ReportForm, reportKey } from "./report-form";

function hasPending(report: Report) {
  return report.attachments.some(({ status }) => status === "pending");
}

export function Provider({ session }: { session: Session }) {
  const [draftNumber, setDraftNumber] = useState(0);
  const [openReport, setOpenReport] = useState<string>();
  const [amendment, setAmendment] = useState<Report>();
  const reports = useQuery({
    queryKey: reportKey,
    queryFn: api.reports,
    refetchInterval: (query) =>
      query.state.data?.some(hasPending) ? 3000 : false,
  });
  const current = useQuery({
    queryKey: [...reportKey, openReport, "current"],
    queryFn: openReport ? () => api.providerReport(openReport) : skipToken,
    refetchInterval: ({ state }) =>
      state.data && hasPending(state.data) ? 3000 : false,
  });

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[3fr_2fr]">
      <div className="grid gap-5">
        <div hidden={!!amendment}>
          <ReportForm
            key={draftNumber}
            session={session}
            onClose={() => setDraftNumber((number) => number + 1)}
          />
        </div>
        {amendment && (
          <ReportForm
            session={session}
            base={amendment}
            currentVersion={current.data?.version}
            onClose={() => setAmendment(undefined)}
          />
        )}
      </div>
      <Panel className="grid gap-3">
        <h2 className="text-lg font-semibold">Submitted reports</h2>
        <ErrorNotice error={reports.error} />
        {reports.isPending && <p role="status">Loading reports…</p>}
        {reports.data?.length === 0 && <p>No reports submitted yet.</p>}
        <ul className="grid gap-3">
          {reports.data?.map((report) => (
            <li
              key={report.id}
              className="grid gap-2 rounded-lg border border-slate-200 p-3"
            >
              <h3 className="font-semibold">{report.patientName}</h3>
              <ReportSnapshot
                report={
                  openReport === report.id ? (current.data ?? report) : report
                }
              />
              <Button
                variant="secondary"
                disabled={!!amendment}
                aria-expanded={openReport === report.id}
                onClick={() =>
                  setOpenReport(
                    openReport === report.id ? undefined : report.id,
                  )
                }
              >
                {openReport === report.id ? "Hide versions" : "View versions"}
              </Button>
              {openReport === report.id && (
                <>
                  <ErrorNotice error={current.error} />
                  {current.isPending && (
                    <p role="status">Loading latest version…</p>
                  )}
                  {current.data && !current.isError && (
                    <Button
                      variant="secondary"
                      disabled={!!amendment}
                      onClick={() => setAmendment(current.data)}
                    >
                      Amend version {current.data.version}
                    </Button>
                  )}
                  <ReportHistory
                    key={report.id}
                    id={report.id}
                    currentVersion={current.data?.version ?? report.version}
                  />
                </>
              )}
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

function ReportSnapshot({
  report,
  historical = false,
}: {
  report: Report;
  historical?: boolean;
}) {
  return (
    <div className="grid gap-1">
      <p className="text-sm font-medium">
        {historical ? "Historical" : "Current"} version {report.version}
      </p>
      <p className="whitespace-pre-wrap break-words">{report.observations}</p>
      <p className="text-sm text-slate-600">
        Pulse {report.vitals.pulse} · Blood pressure{" "}
        {report.vitals.bloodPressure}
      </p>
      {report.attachments.length === 0 && <p>No attachments.</p>}
      {report.attachments.map((attachment) => (
        <Media attachment={attachment} key={attachment.id} />
      ))}
    </div>
  );
}

function ReportHistory({
  id,
  currentVersion,
}: {
  id: string;
  currentVersion: number;
}) {
  const [selected, setSelected] = useState<number>();
  const versions = useQuery({
    queryKey: [...reportKey, id, "versions"],
    queryFn: () => api.providerVersions(id),
  });
  const snapshot = versions.data?.find(
    ({ version }) => version === selected && version < currentVersion,
  );

  return (
    <section className="grid gap-2">
      <h4 className="font-semibold">Version history</h4>
      <ErrorNotice error={versions.error} />
      {versions.isPending && <p role="status">Loading version history…</p>}
      <ol className="grid gap-2">
        {versions.data
          ?.filter(({ version }) => version <= currentVersion)
          .sort((left, right) => right.version - left.version)
          .map(({ version }) => (
            <li key={version}>
              {version === currentVersion ? (
                <p>Version {version} (current)</p>
              ) : (
                <Button
                  variant="secondary"
                  aria-expanded={selected === version}
                  onClick={() =>
                    setSelected(selected === version ? undefined : version)
                  }
                >
                  View version {version}
                </Button>
              )}
            </li>
          ))}
      </ol>
      {snapshot && <ReportSnapshot report={snapshot} historical />}
    </section>
  );
}

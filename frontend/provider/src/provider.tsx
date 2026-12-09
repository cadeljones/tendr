import { skipToken, useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "@tendr/shared/api";
import type { Report, Session } from "@tendr/shared/api";
import {
  Button,
  ErrorNotice,
  Media,
  Panel,
  reportPageSize,
  uniqueReports,
} from "@tendr/shared/ui";
import { ReportForm, reportKey } from "./report-form";

function hasPending(report: Report) {
  return report.attachments.some(({ status }) => status === "pending");
}

export function Provider({ session }: { session: Session }) {
  const [draftNumber, setDraftNumber] = useState(0);
  const [openReport, setOpenReport] = useState<string>();
  const [amendment, setAmendment] = useState<Report>();
  const reports = useInfiniteQuery({
    queryKey: reportKey,
    queryFn: ({ pageParam }) =>
      pageParam ? api.reports(pageParam, reportPageSize) : api.reports(),
    initialPageParam: 0,
    getNextPageParam: (last, pages) =>
      last.length === reportPageSize
        ? pages.length * reportPageSize
        : undefined,
    refetchInterval: (query) =>
      query.state.data?.pages.some((page) => page.some(hasPending))
        ? 3000
        : false,
  });
  const current = useQuery({
    queryKey: [...reportKey, openReport, "current"],
    queryFn: openReport ? () => api.providerReport(openReport) : skipToken,
    refetchInterval: ({ state }) =>
      state.data && hasPending(state.data) ? 3000 : false,
  });
  const listed = uniqueReports(reports.data?.pages);
  const shown =
    amendment && !listed?.some(({ id }) => id === amendment.id)
      ? [amendment, ...(listed ?? [])]
      : listed;

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[3fr_2fr]">
      <a
        className="justify-self-start text-sm font-medium text-teal-800 underline lg:hidden"
        href="#submitted-reports"
      >
        Jump to submitted reports
      </a>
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
            initialBase={amendment}
            latest={current.data}
            onClose={() => setAmendment(undefined)}
          />
        )}
      </div>
      <Panel className="grid gap-3">
        <h2
          id="submitted-reports"
          tabIndex={-1}
          className="text-lg font-semibold"
        >
          Submitted reports
        </h2>
        <ErrorNotice error={reports.error} />
        {reports.isPending && <p role="status">Loading reports…</p>}
        {listed?.length === 0 && <p>No reports submitted yet.</p>}
        <ul className="grid gap-3">
          {shown?.map((report) => (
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
        {reports.hasNextPage && (
          <Button
            variant="secondary"
            disabled={reports.isFetching}
            onClick={() => void reports.fetchNextPage()}
          >
            {reports.isFetchingNextPage
              ? "Loading more reports…"
              : "Load more reports"}
          </Button>
        )}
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
      <p className="text-sm text-slate-600">
        Submitted{" "}
        <time dateTime={report.submittedAt}>
          {new Date(report.submittedAt).toLocaleString()}
        </time>
        {report.updatedAt !== report.submittedAt && (
          <>
            {" · Version updated "}
            <time dateTime={report.updatedAt}>
              {new Date(report.updatedAt).toLocaleString()}
            </time>
          </>
        )}
      </p>
      <p className="whitespace-pre-wrap break-words">{report.observations}</p>
      <p className="text-sm text-slate-600">
        Pulse {report.vitals.pulse} · Blood pressure{" "}
        {report.vitals.bloodPressure}
      </p>
      {report.attachments.length === 0 && <p>No attachments.</p>}
      {!historical &&
        report.attachments.some(
          ({ status }) => status === "failed" || status === "abandoned",
        ) && (
          <p className="text-sm text-slate-600">
            Amend this report to replace unavailable files.
          </p>
        )}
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

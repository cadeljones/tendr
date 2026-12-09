import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState } from "react";
import type { FormEvent } from "react";
import { api, ApiError } from "@tendr/shared/api";
import type { Amendment, Report, Session } from "@tendr/shared/api";
import { Button, ErrorNotice, Panel } from "@tendr/shared/ui";
import { FileUploadRow, useFileUploads } from "./file-uploads";
import { mediaAccept } from "./upload";

export const reportKey = ["provider", "reports"];
const maxFiles = 20;

export function ReportForm({
  session,
  base,
  currentVersion,
  onClose,
}: {
  session: Session;
  base?: Report;
  currentVersion?: number;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const patients = useQuery({
    queryKey: ["provider", "patients"],
    queryFn: api.patients,
    enabled: !base,
  });
  const [patientId, setPatientId] = useState(base?.patientId ?? "");
  const [observations, setObservations] = useState(base?.observations ?? "");
  const [pulse, setPulse] = useState(base ? String(base.vitals.pulse) : "");
  const [bloodPressure, setBloodPressure] = useState(
    base?.vitals.bloodPressure ?? "",
  );
  const [removed, setRemoved] = useState<string[]>([]);
  const [limitError, setLimitError] = useState<Error>();
  const submitAttempt = useRef<{ payload: string; key: string }>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const formatsId = useId();
  useEffect(() => {
    if (base) heading.current?.focus();
  }, [base]);
  const uploads = useFileUploads(patientId, session.csrfToken, () => {
    void client.invalidateQueries({ queryKey: reportKey });
  });
  const submit = useMutation({
    networkMode: "always",
    mutationFn: (body: Omit<Amendment, "baseVersion">) =>
      base
        ? api.amend(
            base.id,
            { ...body, baseVersion: base.version },
            session.csrfToken,
          )
        : api.submitReport({ ...body, patientId }, session.csrfToken),
    onSuccess: (report) => {
      client.setQueryData<Report[]>(reportKey, (previous) =>
        previous?.some(({ id }) => id === report.id)
          ? previous.map((item) =>
              item.id === report.id && item.version <= report.version
                ? report
                : item,
            )
          : [report, ...(previous ?? [])],
      );
      client.setQueryData<Report>(
        [...reportKey, report.id, "current"],
        (previous) =>
          previous && previous.version >= report.version ? previous : report,
      );
      void client.invalidateQueries({ queryKey: reportKey });
    },
    onError: (error) => {
      if (base && error instanceof ApiError && error.status === 409) {
        void client.invalidateQueries({ queryKey: reportKey });
      }
    },
  });

  const attachments = base?.attachments ?? [];
  const replacements = new Map(
    uploads.files.flatMap((entry) =>
      entry.replaces ? [[entry.replaces, entry] as const] : [],
    ),
  );
  const additions = uploads.files.filter((entry) => !entry.replaces);
  const fileCount = attachments.length - removed.length + additions.length;
  const undeclared = uploads.files.some(({ declared }) => !declared);
  const active = uploads.files.some(({ state }) => state === "active");
  const paused = uploads.files.some(({ state }) => state === "paused");
  const frozen = submit.isPending || submit.isSuccess;
  const stale =
    base && currentVersion !== undefined && currentVersion > base.version;

  function selectFiles(selected: File[], replaces?: string) {
    if (!selected.length) return;
    if (!replaces && fileCount + selected.length > maxFiles) {
      setLimitError(
        new ApiError(
          0,
          `A report can have up to ${maxFiles} attachments. Select fewer files.`,
        ),
      );
      if (fileInput.current) fileInput.current.value = "";
      return;
    }
    setLimitError(undefined);
    uploads.add(selected, replaces);
  }

  function submitReport(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (frozen || undeclared || (!base && !patientId)) return;

    const body = {
      observations: observations.trim(),
      vitals: { pulse: Number(pulse), bloodPressure: bloodPressure.trim() },
      attachmentIds: [
        ...attachments
          .filter(({ id }) => !removed.includes(id))
          .map(({ id }) => replacements.get(id)?.declared?.id ?? id),
        ...additions.flatMap(({ declared }) => (declared ? [declared.id] : [])),
      ],
    };
    if (!body.observations || !body.vitals.bloodPressure) return;
    const payload = JSON.stringify({ ...body, patientId });
    if (submitAttempt.current?.payload !== payload) {
      submitAttempt.current = { payload, key: crypto.randomUUID() };
    }
    submit.mutate({ ...body, idempotencyKey: submitAttempt.current.key });
  }

  return (
    <Panel>
      <form onSubmit={submitReport} className="grid gap-4" autoComplete="off">
        <div>
          <h2
            ref={heading}
            tabIndex={base ? -1 : undefined}
            className="text-xl font-semibold"
          >
            {base ? `Amend version ${base.version}` : "New visit report"}
          </h2>
          <p className="mt-1 text-sm text-slate-600">
            {base
              ? `${base.patientName} · Saving creates a new version; earlier versions stay unchanged.`
              : "Send observations and vitals to the triage team."}{" "}
            Files can finish uploading after you submit. Unsubmitted fields and
            selected files stay in this tab only.
          </p>
        </div>
        {stale && !submit.isSuccess && (
          <p role="status">
            Version {currentVersion} is now current. This draft still uses
            version {base.version}; the server won’t overwrite the newer
            version.
          </p>
        )}
        {!base && (
          <>
            <ErrorNotice error={patients.error} />
            <label>
              Patient
              <select
                required
                value={patientId}
                disabled={
                  frozen || !!uploads.files.length || patients.isPending
                }
                onChange={(event) => setPatientId(event.target.value)}
              >
                <option value="">
                  {patients.isPending
                    ? "Loading patients…"
                    : "Select a patient"}
                </option>
                {patients.data?.map((patient) => (
                  <option key={patient.id} value={patient.id}>
                    {patient.name}
                  </option>
                ))}
              </select>
            </label>
          </>
        )}
        <label>
          Observations
          <textarea
            required
            rows={5}
            maxLength={10_000}
            value={observations}
            readOnly={frozen}
            onChange={(event) => setObservations(event.target.value)}
          />
        </label>
        <div className="grid gap-4 sm:grid-cols-2">
          <label>
            Pulse
            <input
              type="number"
              required
              min="1"
              max="350"
              inputMode="numeric"
              value={pulse}
              readOnly={frozen}
              onChange={(event) => setPulse(event.target.value)}
            />
          </label>
          <label>
            Blood pressure
            <input
              required
              placeholder="120/80"
              pattern="[0-9]{1,3}/[0-9]{1,3}"
              title="Use the format 120/80"
              value={bloodPressure}
              readOnly={frozen}
              onChange={(event) => setBloodPressure(event.target.value)}
            />
          </label>
        </div>
        {base && attachments.length > 0 && (
          <section className="grid gap-2">
            <h3 className="font-semibold">
              Attachments from version {base.version}
            </h3>
            <ul className="grid gap-2">
              {attachments.map((attachment) => {
                const replaced = replacements.has(attachment.id);
                const excluded = removed.includes(attachment.id);
                return (
                  <li
                    key={attachment.id}
                    className="grid gap-2 rounded-lg border border-slate-200 p-3"
                  >
                    <p className="break-all">
                      {attachment.filename} ·{" "}
                      {replaced
                        ? "Replacement selected"
                        : excluded
                          ? "Marked for removal"
                          : attachment.status}
                    </p>
                    {!frozen &&
                      !replaced &&
                      (excluded ? (
                        <Button
                          variant="secondary"
                          disabled={fileCount >= maxFiles}
                          onClick={() =>
                            setRemoved((previous) =>
                              previous.filter((id) => id !== attachment.id),
                            )
                          }
                        >
                          Keep {attachment.filename}
                        </Button>
                      ) : (
                        <>
                          <Button
                            variant="secondary"
                            onClick={() =>
                              setRemoved((previous) => [
                                ...previous,
                                attachment.id,
                              ])
                            }
                          >
                            Remove {attachment.filename}
                          </Button>
                          {patientId && (
                            <label>
                              Replace {attachment.filename}
                              <input
                                type="file"
                                accept={mediaAccept}
                                onChange={(event) =>
                                  selectFiles(
                                    Array.from(event.target.files ?? []),
                                    attachment.id,
                                  )
                                }
                              />
                            </label>
                          )}
                        </>
                      ))}
                  </li>
                );
              })}
            </ul>
          </section>
        )}
        <label>
          Video and photos
          <input
            ref={fileInput}
            type="file"
            multiple
            accept={mediaAccept}
            aria-label="Video"
            aria-describedby={formatsId}
            disabled={!patientId || frozen || fileCount >= maxFiles}
            onChange={(event) =>
              selectFiles(Array.from(event.target.files ?? []))
            }
          />
        </label>
        <p id={formatsId} className="text-sm text-slate-600">
          Add videos or photos from your library: MP4, MOV, JPEG, HEIC, or HEIF.{" "}
          {fileCount} of {maxFiles} attachments selected.
        </p>
        {base && !patientId && (
          <p role="status">
            This report does not include a patient ID for new uploads.
          </p>
        )}
        <ErrorNotice error={limitError} />
        {uploads.files.length > 0 && (
          <ul className="grid gap-2" aria-label="Selected files">
            {uploads.files.map((entry) => (
              <FileUploadRow
                key={entry.id}
                entry={entry}
                replacement={
                  attachments.find(({ id }) => id === entry.replaces)?.filename
                }
                onRetry={() => void uploads.retry(entry)}
                onRemove={
                  frozen
                    ? undefined
                    : () => {
                        uploads.remove(entry.id);
                        setLimitError(undefined);
                        if (fileInput.current) fileInput.current.value = "";
                      }
                }
              />
            ))}
          </ul>
        )}
        <ErrorNotice error={submit.error} />
        {submit.isSuccess ? (
          <>
            <p role="status" className="font-semibold text-teal-900">
              {base
                ? `Amendment submitted as version ${submit.data.version}.`
                : "Report submitted."}
            </p>
            {paused && (
              <p>
                Retry paused uploads before leaving if you want these files to
                reach triage.
              </p>
            )}
            <Button
              variant="secondary"
              disabled={active}
              className="justify-self-start"
              onClick={onClose}
            >
              {base ? "Finish amendment" : "Start another report"}
            </Button>
          </>
        ) : (
          <>
            {undeclared && (
              <p role="status">
                Wait for each file to be declared, or remove files that cannot
                start.
              </p>
            )}
            {submit.isPending && (
              <p role="status">Submitting {base ? "amendment" : "report"}…</p>
            )}
            <Button
              type="submit"
              className="justify-self-start"
              disabled={submit.isPending || (!base && !patientId) || undeclared}
            >
              {base ? "Submit amendment" : "Submit report"}
            </Button>
            {base && (
              <Button
                variant="secondary"
                disabled={submit.isPending}
                className="justify-self-start"
                onClick={onClose}
              >
                Discard amendment draft
              </Button>
            )}
          </>
        )}
      </form>
    </Panel>
  );
}

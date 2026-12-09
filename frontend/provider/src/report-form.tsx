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
type DraftFields = {
  observations: string;
  pulse: string;
  bloodPressure: string;
};

const fieldLabels: Record<keyof DraftFields, string> = {
  observations: "Observations",
  pulse: "Pulse",
  bloodPressure: "Blood pressure",
};

function reportFields(report: Report): DraftFields {
  return {
    observations: report.observations,
    pulse: String(report.vitals.pulse),
    bloodPressure: report.vitals.bloodPressure,
  };
}

export function ReportForm({
  session,
  initialBase,
  latest,
  onClose,
}: {
  session: Session;
  initialBase?: Report;
  latest?: Report;
  onClose: () => void;
}) {
  const client = useQueryClient();
  const [base, setBase] = useState(initialBase);
  const patients = useQuery({
    queryKey: ["provider", "patients"],
    queryFn: api.patients,
    enabled: !base,
  });
  const [selectedPatientId, setPatientId] = useState("");
  const patientId = base ? base.patientId : selectedPatientId;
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
  const newer =
    base && latest && latest.version > base.version ? latest : undefined;
  const versionConflict =
    base &&
    submit.error instanceof ApiError &&
    submit.error.status === 409 &&
    /changed/i.test(submit.error.message);
  const dirty =
    active ||
    paused ||
    (!submit.isSuccess &&
      (uploads.files.length > 0 ||
        removed.length > 0 ||
        observations !== (base?.observations ?? "") ||
        pulse !== (base ? String(base.vitals.pulse) : "") ||
        bloodPressure !== (base?.vitals.bloodPressure ?? "")));
  useEffect(() => {
    if (!dirty) return;
    function beforeUnload(event: BeforeUnloadEvent) {
      event.preventDefault();
      event.returnValue = true;
    }
    function beforeLeave(event: Event) {
      event.stopImmediatePropagation();
      if (
        !window.confirm(
          "Leave this draft? Unsent changes and unfinished uploads will be lost.",
        )
      )
        event.preventDefault();
    }
    window.addEventListener("beforeunload", beforeUnload);
    window.addEventListener("tendr:leave", beforeLeave);
    return () => {
      window.removeEventListener("beforeunload", beforeUnload);
      window.removeEventListener("tendr:leave", beforeLeave);
    };
  }, [dirty]);

  function close() {
    if (
      (active || paused) &&
      !window.confirm(
        "Leave without finishing these uploads? The remaining files won’t reach triage.",
      )
    )
      return;
    onClose();
  }

  function reapply(newBase: Report, fields: DraftFields) {
    // Docs: docs/domains/visit.md#amend-a-report
    const latestIds = new Set(newBase.attachments.map(({ id }) => id));
    setRemoved((previous) => previous.filter((id) => latestIds.has(id)));
    uploads.keepAsAdditions(latestIds);
    setObservations(fields.observations);
    setPulse(fields.pulse);
    setBloodPressure(fields.bloodPressure);
    setBase(newBase);
    submit.reset();
    setLimitError(undefined);
  }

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
    if (
      frozen ||
      newer ||
      versionConflict ||
      undeclared ||
      !patientId ||
      fileCount > maxFiles
    )
      return;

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
    const payload = JSON.stringify({
      ...body,
      patientId,
      baseVersion: base?.version,
    });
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
        {!base && (
          <>
            <ErrorNotice error={patients.error} />
            <label>
              Patient
              <select
                required
                value={patientId}
                disabled={
                  frozen || !!uploads.files.length || !patients.data?.length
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
            {!patients.isPending && patients.data?.length === 0 && (
              <p role="status">
                No patients are listed. Ask your office to add the patient
                before submitting.
              </p>
            )}
            {!frozen && uploads.files.length > 0 && (
              <p>Remove the selected files to switch patients.</p>
            )}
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
          {!patientId && " Select a patient to add files."}
          {fileCount >= maxFiles && " Remove files before adding more."}
        </p>
        {fileCount > maxFiles && (
          <p role="status">
            Remove enough attachments to stay within the limit before
            submitting.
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
        {!versionConflict && <ErrorNotice error={submit.error} />}
        {base && newer && !submit.isSuccess && (
          <AmendmentReview
            key={newer.version}
            base={base}
            latest={newer}
            draft={{ observations, pulse, bloodPressure }}
            keepsReplacementAsAddition={uploads.files.some(
              ({ replaces }) =>
                replaces &&
                !newer.attachments.some(({ id }) => id === replaces),
            )}
            disabled={submit.isPending}
            onApply={(fields) => reapply(newer, fields)}
          />
        )}
        {base && versionConflict && !newer && (
          <div className="grid gap-2">
            <p role="alert">
              This report changed. Your draft is still here. Load the latest
              version to review your changes.
            </p>
            <Button
              variant="secondary"
              className="justify-self-start"
              onClick={() =>
                void client.refetchQueries({
                  queryKey: [...reportKey, base.id, "current"],
                  exact: true,
                })
              }
            >
              Load latest version
            </Button>
          </div>
        )}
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
              onClick={close}
            >
              {base ? "Finish amendment" : "Start another report"}
            </Button>
          </>
        ) : (
          <>
            {undeclared && (
              <p role="status">
                Wait for each upload to start. If a file can’t start, retry its
                upload or remove it.
              </p>
            )}
            {submit.isPending && (
              <p role="status">Submitting {base ? "amendment" : "report"}…</p>
            )}
            <Button
              type="submit"
              className="justify-self-start"
              disabled={
                submit.isPending ||
                !patientId ||
                undeclared ||
                !!newer ||
                !!versionConflict ||
                fileCount > maxFiles
              }
            >
              {base ? "Submit amendment" : "Submit report"}
            </Button>
            {base && (
              <Button
                variant="secondary"
                disabled={submit.isPending}
                className="justify-self-start"
                onClick={close}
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

function AmendmentReview({
  base,
  latest,
  draft,
  keepsReplacementAsAddition,
  disabled,
  onApply,
}: {
  base: Report;
  latest: Report;
  draft: DraftFields;
  keepsReplacementAsAddition: boolean;
  disabled: boolean;
  onApply: (fields: DraftFields) => void;
}) {
  const [choices, setChoices] = useState<
    Partial<Record<keyof DraftFields, string>>
  >({});
  const before = reportFields(base);
  const current = reportFields(latest);
  const fields = (Object.keys(fieldLabels) as (keyof DraftFields)[]).map(
    (key) => {
      const edited = draft[key].trim() !== before[key];
      const changed = current[key] !== before[key];
      const conflict = edited && changed && draft[key].trim() !== current[key];
      return { key, edited, conflict };
    },
  );
  const newAttachments = latest.attachments.filter(
    ({ id }) => !base.attachments.some((original) => original.id === id),
  );

  return (
    <section
      className="grid gap-3 rounded-lg border border-amber-400 bg-amber-50 p-3"
      aria-label="Review newer report"
    >
      <h3 className="font-semibold" role="status">
        Version {latest.version} is now current.
      </h3>
      <p>
        Review the latest values and choose what to keep where both versions
        changed. Applying these choices updates this draft only. Nothing is sent
        until you submit again.
      </p>
      {fields.map(({ key, edited, conflict }) => (
        <div key={key} className="grid gap-1 break-words">
          <h4 className="font-medium">{fieldLabels[key]}</h4>
          <p className="whitespace-pre-wrap">Latest: {current[key]}</p>
          {edited && (
            <p className="whitespace-pre-wrap">Your draft: {draft[key]}</p>
          )}
          {conflict ? (
            <label>
              Choose {fieldLabels[key].toLowerCase()} for this amendment
              <select
                value={choices[key] ?? ""}
                onChange={(event) => {
                  const value = event.target.value;
                  setChoices((previous) => ({ ...previous, [key]: value }));
                }}
              >
                <option value="">Choose which value to keep</option>
                <option value="latest">Keep latest value</option>
                <option value="draft">Use my draft value</option>
              </select>
            </label>
          ) : (
            <p className="text-sm text-slate-700">
              {edited
                ? "Your edit will carry over."
                : "The latest value will be kept."}
            </p>
          )}
        </div>
      ))}
      {newAttachments.length > 0 && (
        <p className="break-all">
          Newer attachments will be kept:{" "}
          {newAttachments.map(({ filename }) => filename).join(", ")}.
        </p>
      )}
      <p>
        Your selected files stay in this draft. Removals and replacements apply
        only to the same files still on the latest version.
      </p>
      {keepsReplacementAsAddition && (
        <p>
          If an original is no longer on the latest version, your replacement
          becomes an added file.
        </p>
      )}
      <Button
        variant="secondary"
        className="justify-self-start"
        disabled={
          disabled ||
          fields.some(({ key, conflict }) => conflict && !choices[key])
        }
        onClick={() => {
          const next = { ...current };
          for (const { key, edited, conflict } of fields) {
            if (edited && (!conflict || choices[key] === "draft"))
              next[key] = draft[key];
          }
          onApply(next);
        }}
      >
        Apply choices to version {latest.version} draft
      </Button>
    </section>
  );
}

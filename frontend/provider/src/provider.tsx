import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { api, ApiError } from "@tendr/shared/api";
import type { Report, Session, SubmitReport, Upload } from "@tendr/shared/api";
import { Button, ErrorNotice, Media, Panel } from "@tendr/shared/ui";
import { transferVideo, videoProblem } from "./upload";

const reportKey = ["provider", "reports"];

export function Provider({ session }: { session: Session }) {
  const [draftNumber, setDraftNumber] = useState(0);
  const reports = useQuery({
    queryKey: reportKey,
    queryFn: api.reports,
    refetchInterval: (query) =>
      query.state.data?.some((report) =>
        report.attachments.some(({ status }) => status === "pending"),
      )
        ? 3000
        : false,
  });

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[3fr_2fr]">
      <ReportForm
        key={draftNumber}
        session={session}
        onNew={() => setDraftNumber((number) => number + 1)}
      />
      <Panel className="grid gap-3">
        <h2 className="text-lg font-semibold">Submitted reports</h2>
        <ErrorNotice error={reports.error} />
        {reports.isPending && <p role="status">Loading reports…</p>}
        {reports.data?.length === 0 && <p>No reports submitted yet.</p>}
        <ul className="grid gap-3">
          {reports.data?.map((report) => (
            <li
              key={report.id}
              className="grid gap-1 rounded-lg border border-slate-200 p-3"
            >
              <h3 className="font-semibold">{report.patientName}</h3>
              <p className="whitespace-pre-wrap break-words">
                {report.observations}
              </p>
              <p className="text-sm text-slate-600">
                Pulse {report.vitals.pulse} · Blood pressure{" "}
                {report.vitals.bloodPressure}
              </p>
              {report.attachments.map((attachment) => (
                <Media attachment={attachment} key={attachment.id} />
              ))}
            </li>
          ))}
        </ul>
      </Panel>
    </div>
  );
}

function ReportForm({
  session,
  onNew,
}: {
  session: Session;
  onNew: () => void;
}) {
  const client = useQueryClient();
  const patients = useQuery({
    queryKey: ["provider", "patients"],
    queryFn: api.patients,
  });
  const [patientId, setPatientId] = useState("");
  const [observations, setObservations] = useState("");
  const [pulse, setPulse] = useState("");
  const [bloodPressure, setBloodPressure] = useState("");
  const [file, setFile] = useState<File>();
  const [declared, setDeclared] = useState<Upload>();
  const [progress, setProgress] = useState({ accepted: 0, total: 0 });
  const transfer = useRef<AbortController>(null);
  const submitAttempt = useRef<{ payload: string; key: string }>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => () => transfer.current?.abort(), []);

  const upload = useMutation({
    mutationFn: ({
      selected,
      existingUpload,
      signal,
    }: {
      selected: File;
      existingUpload?: Upload;
      signal: AbortSignal;
    }) =>
      transferVideo({
        file: selected,
        patientId,
        csrf: session.csrfToken,
        existingUpload,
        onDeclared: setDeclared,
        onProgress: setProgress,
        signal,
      }),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: reportKey });
    },
  });
  const submit = useMutation({
    mutationFn: (body: SubmitReport) =>
      api.submitReport(body, session.csrfToken),
    onSuccess: (report) => {
      client.setQueryData<Report[]>(reportKey, (previous) => [
        report,
        ...(previous ?? []).filter(({ id }) => id !== report.id),
      ]);
      void client.invalidateQueries({ queryKey: reportKey });
    },
  });

  function startVideo(selected: File, existingUpload?: Upload) {
    const controller = new AbortController();
    transfer.current = controller;
    upload.mutate({ selected, existingUpload, signal: controller.signal });
  }

  function selectVideo(selected?: File) {
    setFile(selected);
    setDeclared(undefined);
    setProgress({ accepted: 0, total: 0 });
    upload.reset();
    if (selected && !videoProblem(selected)) startVideo(selected);
  }

  function submitReport(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (submit.isPending || submit.isSuccess || (file && !declared)) return;

    const body = {
      patientId,
      observations: observations.trim(),
      vitals: { pulse: Number(pulse), bloodPressure: bloodPressure.trim() },
      attachmentIds: declared ? [declared.id] : [],
    };
    if (!body.observations || !body.vitals.bloodPressure) return;
    const payload = JSON.stringify(body);
    if (submitAttempt.current?.payload !== payload) {
      submitAttempt.current = { payload, key: crypto.randomUUID() };
    }
    submit.mutate({ ...body, idempotencyKey: submitAttempt.current.key });
  }

  const frozen = submit.isPending || submit.isSuccess;
  const invalidVideo = file && videoProblem(file);

  return (
    <Panel>
      <form onSubmit={submitReport} className="grid gap-4">
        <div>
          <h2 className="text-xl font-semibold">New visit report</h2>
          <p className="mt-1 text-sm text-slate-600">
            Send observations and vitals to the triage team. A video can finish
            uploading after you submit.
          </p>
        </div>
        <ErrorNotice error={patients.error} />
        <label>
          Patient
          <select
            required
            value={patientId}
            disabled={frozen || !!file || patients.isPending}
            onChange={(event) => setPatientId(event.target.value)}
          >
            <option value="">
              {patients.isPending ? "Loading patients…" : "Select a patient"}
            </option>
            {patients.data?.map((patient) => (
              <option key={patient.id} value={patient.id}>
                {patient.name}
              </option>
            ))}
          </select>
        </label>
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
        <label>
          Video
          <input
            ref={fileInput}
            type="file"
            accept="video/mp4,.mp4"
            disabled={!patientId || frozen || upload.isPending}
            onChange={(event) => selectVideo(event.target.files?.[0])}
          />
        </label>
        {file && (
          <div className="grid justify-items-start gap-2 rounded-lg bg-slate-50 p-3">
            <p className="break-all font-medium">{file.name}</p>
            {invalidVideo && (
              <ErrorNotice error={new ApiError(0, invalidVideo)} />
            )}
            {upload.isPending && (
              <p role="status">
                {progress.total
                  ? `Uploading video: ${progress.accepted} of ${progress.total} parts accepted`
                  : "Starting video upload…"}
              </p>
            )}
            {upload.isSuccess && (
              <p role="status">
                Video uploaded. Processing may still be pending.
              </p>
            )}
            {upload.isError && (
              <>
                <ErrorNotice error={upload.error} />
                <Button
                  variant="secondary"
                  disabled={submit.isPending}
                  onClick={() => startVideo(file, declared)}
                >
                  Retry upload
                </Button>
              </>
            )}
            {!frozen && !upload.isPending && (
              <Button
                variant="secondary"
                onClick={() => {
                  if (fileInput.current) fileInput.current.value = "";
                  selectVideo();
                }}
              >
                Remove video
              </Button>
            )}
          </div>
        )}
        <ErrorNotice error={submit.error} />
        {submit.isSuccess ? (
          <>
            <p role="status" className="font-semibold text-teal-900">
              Report submitted.
            </p>
            <Button
              variant="secondary"
              disabled={upload.isPending}
              className="justify-self-start"
              onClick={onNew}
            >
              Start another report
            </Button>
          </>
        ) : (
          <Button
            type="submit"
            className="justify-self-start"
            disabled={submit.isPending || !patientId || (!!file && !declared)}
          >
            Submit report
          </Button>
        )}
      </form>
    </Panel>
  );
}

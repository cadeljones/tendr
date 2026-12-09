import type { components } from "./schema.generated";

type Schema = components["schemas"];
export type Role = Schema["User"]["role"];
export type Session = Schema["Session"];
export type Patient = Schema["Patient"];
export type Vitals = Schema["Vitals"];
export type Attachment = Schema["Attachment"];
export type Report = Schema["Report"];
export type SubmitReport = Schema["Submission"];
export type Upload = Schema["Upload"];
export type UploadStatus = Schema["UploadProgress"];

export type Amendment = Schema["Amendment"];
export type Claim = Schema["Claim"];
export type Staff = Schema["Staff"];
export type OfficePatient = Patient;

export interface TriageActions {
  review: Schema["Review"];
  flag: Schema["Flag"];
  outreach: Schema["Outreach"];
  "follow-up": Schema["FollowUp"];
  "dispose-media": Schema["DisposeMedia"];
}

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<Result>(
  path: string,
  body?: object,
  csrfToken?: string,
): Promise<Result> {
  const headers = new Headers();
  if (body !== undefined) headers.set("Content-Type", "application/json");
  if (csrfToken !== undefined) headers.set("X-CSRF-Token", csrfToken);
  const response = await fetch(`/api${path}`, {
    credentials: "same-origin",
    method: body === undefined ? "GET" : "POST",
    headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    cache: "no-store",
  });

  if (!response.ok) {
    const problem = await response.json().catch(() => null);
    throw new ApiError(
      response.status,
      typeof problem?.detail === "string"
        ? problem.detail
        : `Request failed (${response.status}).`,
    );
  }

  if (response.status === 204 || path === "/auth/logout")
    return undefined as Result;
  return response.json() as Promise<Result>;
}

const segment = encodeURIComponent;

function reportPage(path: string, offset?: number, limit?: number) {
  if (offset === undefined && limit === undefined)
    return request<Report[]>(path);
  return request<Report[]>(
    `${path}?offset=${offset ?? 0}&limit=${limit ?? 50}`,
  );
}

export const api = {
  health: () => request<unknown>("/health"),
  login: (body: { username: string; password: string }) =>
    request<Session>("/auth/login", body),
  session: async () => {
    try {
      return await request<Session>("/auth/session");
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) return null;
      throw error;
    }
  },
  setPassword: (password: string, csrf: string) =>
    request<Session>("/auth/password", { password }, csrf),
  logout: (csrf: string) => request<unknown>("/auth/logout", {}, csrf),
  patients: () => request<Patient[]>("/patients"),
  reports: (offset?: number, limit?: number) =>
    reportPage("/reports", offset, limit),
  submitReport: (body: SubmitReport, csrf: string) =>
    request<Report>("/reports", body, csrf),
  providerReport: (id: string) => request<Report>(`/reports/${segment(id)}`),
  providerVersions: (id: string) =>
    request<Report[]>(`/reports/${segment(id)}/versions`),
  amend: (id: string, body: Amendment, csrf: string) =>
    request<Report>(`/reports/${segment(id)}/amend`, body, csrf),
  createUpload: (body: Schema["UploadRequest"], csrf: string) =>
    request<Upload>("/uploads", body, csrf),
  uploadStatus: (id: string) =>
    request<UploadStatus>(`/uploads/${segment(id)}`),
  signPart: (id: string, partNumber: number, csrf: string) =>
    request<{ url: string }>(
      `/uploads/${segment(id)}/parts`,
      { partNumber },
      csrf,
    ),
  completeUpload: (id: string, csrf: string) =>
    request<Attachment>(`/uploads/${segment(id)}/complete`, {}, csrf),
  playback: (id: string) =>
    request<{ url: string }>(`/attachments/${segment(id)}/playback`),
  triage: (offset?: number, limit?: number) =>
    reportPage("/triage", offset, limit),
  triageReport: (id: string) => request<Report>(`/triage/${segment(id)}`),
  triageVersions: (id: string) =>
    request<Report[]>(`/triage/${segment(id)}/versions`),
  claim: (id: string, body: Claim, csrf: string) =>
    request<Report>(`/triage/${segment(id)}/claim`, body, csrf),
  triageAction: <Action extends keyof TriageActions>(
    id: string,
    action: Action,
    body: TriageActions[Action],
    csrf: string,
  ) => request<Report>(`/triage/${segment(id)}/${action}`, body, csrf),
  officeStaff: () => request<Staff[]>("/office/staff"),
  createStaff: (body: Schema["NewStaff"], csrf: string) =>
    request<Schema["IssuedStaff"]>("/office/staff", body, csrf),
  resetStaff: (id: string, csrf: string) =>
    request<Schema["Handoff"]>(`/office/staff/${segment(id)}/reset`, {}, csrf),
  revokeStaff: (id: string, csrf: string) =>
    request<void>(`/office/staff/${segment(id)}/revoke`, {}, csrf),
  officePatients: () => request<OfficePatient[]>("/office/patients"),
  createPatient: (body: Schema["NewPatient"], csrf: string) =>
    request<OfficePatient>("/office/patients", body, csrf),
};

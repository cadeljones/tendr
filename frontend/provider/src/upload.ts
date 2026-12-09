import { api, ApiError } from "@tendr/shared/api";
import type { Upload } from "@tendr/shared/api";

export function videoProblem(file: File) {
  if (!file.size) return "Choose a video that is not empty.";
  if (file.size > 64 * 1024 * 1024)
    return "Choose a video no larger than 64 MiB.";
  if (file.type !== "video/mp4" && (file.type || !/\.mp4$/i.test(file.name)))
    return "Choose an MP4 video.";
}

export async function transferVideo({
  file,
  patientId,
  csrf,
  existingUpload,
  onDeclared,
  onProgress,
  signal,
}: {
  file: File;
  patientId: string;
  csrf: string;
  existingUpload?: Upload;
  onDeclared: (upload: Upload) => void;
  onProgress: (progress: { accepted: number; total: number }) => void;
  signal: AbortSignal;
}) {
  signal.throwIfAborted();
  const upload =
    existingUpload ??
    (await api.createUpload(
      {
        patientId,
        filename: file.name,
        contentType: "video/mp4",
        size: file.size,
      },
      csrf,
    ));
  signal.throwIfAborted();
  onDeclared(upload);

  const status = existingUpload ? await api.uploadStatus(upload.id) : null;
  const partSize = status?.partSize ?? upload.partSize;
  if (!Number.isSafeInteger(partSize) || partSize <= 0)
    throw new ApiError(0, "The server returned an invalid upload part size.");

  const total = Math.ceil(file.size / partSize);
  const done = new Set(
    status?.completedParts.map(({ partNumber }) => partNumber),
  );
  onProgress({ accepted: done.size, total });

  for (let partNumber = 1; partNumber <= total; partNumber += 1) {
    if (done.has(partNumber)) continue;
    signal.throwIfAborted();
    const { url } = await api.signPart(upload.id, partNumber, csrf);
    const start = (partNumber - 1) * partSize;
    const response = await fetch(url, {
      method: "PUT",
      body: file.slice(start, Math.min(start + partSize, file.size)),
      credentials: "omit",
      signal,
    });
    if (!response.ok)
      throw new ApiError(
        0,
        "Video transfer paused. Retry to resume from accepted parts.",
      );
    done.add(partNumber);
    onProgress({ accepted: done.size, total });
  }

  signal.throwIfAborted();
  return api.completeUpload(upload.id, csrf);
}

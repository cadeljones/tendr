import { api, ApiError } from "@tendr/shared/api";
import type { Upload } from "@tendr/shared/api";

const mediaTypes = {
  mp4: "video/mp4",
  mov: "video/quicktime",
  jpg: "image/jpeg",
  jpeg: "image/jpeg",
  heic: "image/heic",
  heif: "image/heif",
} as const;

type ContentType = (typeof mediaTypes)[keyof typeof mediaTypes];

const mediaFamilies = [
  [
    "video/mp4",
    "video/quicktime",
    "video/x-quicktime",
    "video/x-m4v",
    "application/mp4",
  ],
  ["image/jpeg", "image/jpg", "image/pjpeg"],
  ["image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"],
];

export const mediaAccept = [
  ...new Set(Object.values(mediaTypes)),
  ...Object.keys(mediaTypes).map((extension) => `.${extension}`),
].join(",");

export function describeFile(file: File) {
  const filename = file.name.trim();
  const extension = filename.match(/^.+\.([^.]+)$/)?.[1]?.toLowerCase();
  const contentType =
    extension && Object.hasOwn(mediaTypes, extension)
      ? mediaTypes[extension as keyof typeof mediaTypes]
      : undefined;
  if (!file.size)
    return { problem: "This file is empty. Choose another video or photo." };
  if (file.size > 64 * 1024 * 1024)
    return { problem: "Choose a file no larger than 64 MiB." };
  if (filename.length > 255)
    return { problem: "Choose a file with a shorter name." };
  if (
    !contentType ||
    (file.type &&
      file.type !== "application/octet-stream" &&
      !mediaFamilies.some(
        (types) => types.includes(contentType) && types.includes(file.type),
      ))
  )
    return { problem: "Choose a JPEG, HEIC, HEIF, MOV, or MP4 file." };
  return { contentType };
}

export async function transferFile({
  file,
  contentType,
  patientId,
  csrf,
  existingUpload,
  onDeclared,
  onProgress,
  signal,
}: {
  file: File;
  contentType: ContentType;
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
        contentType,
        size: file.size,
      },
      csrf,
    ));
  signal.throwIfAborted();
  onDeclared(upload);

  const status = existingUpload ? await api.uploadStatus(upload.id) : null;
  signal.throwIfAborted();
  const partSize = status?.partSize ?? upload.partSize;
  if (!Number.isSafeInteger(partSize) || partSize <= 0)
    throw new ApiError(
      0,
      "The upload couldn’t start. Try again or pick another file.",
    );

  const total = Math.ceil(file.size / partSize);
  const done = new Set(
    status?.completedParts.map(({ partNumber }) => partNumber),
  );
  onProgress({ accepted: done.size, total });

  for (let partNumber = 1; partNumber <= total; partNumber += 1) {
    if (done.has(partNumber)) continue;
    signal.throwIfAborted();
    const { url } = await api.signPart(upload.id, partNumber, csrf);
    signal.throwIfAborted();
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
        "The upload paused. Retry to continue where it left off.",
      );
    done.add(partNumber);
    onProgress({ accepted: done.size, total });
  }

  signal.throwIfAborted();
  return api.completeUpload(upload.id, csrf);
}

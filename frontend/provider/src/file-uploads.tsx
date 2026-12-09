import { useEffect, useRef, useState } from "react";
import { ApiError } from "@tendr/shared/api";
import type { Upload } from "@tendr/shared/api";
import { Button, ErrorNotice } from "@tendr/shared/ui";
import { describeFile, transferFile } from "./upload";

type FileUpload = {
  id: string;
  file: File;
  replaces?: string;
  declared?: Upload;
  progress?: { accepted: number; total: number };
  state: "invalid" | "active" | "paused" | "uploaded";
  error?: Error;
};

export function useFileUploads(
  patientId: string,
  csrf: string,
  onUploaded: () => void,
) {
  const [files, setFiles] = useState<FileUpload[]>([]);
  const transfers = useRef(new Map<string, AbortController>());

  useEffect(() => {
    const controllers = transfers.current;
    return () => {
      for (const controller of controllers.values()) controller.abort();
      controllers.clear();
    };
  }, []);

  function update(id: string, change: Partial<FileUpload>) {
    setFiles((previous) =>
      previous.map((entry) =>
        entry.id === id ? { ...entry, ...change } : entry,
      ),
    );
  }

  async function start(entry: FileUpload) {
    const { file, id, declared } = entry;
    const { contentType, problem } = describeFile(file);
    if (!contentType) {
      update(id, { state: "invalid", error: new ApiError(0, problem) });
      return;
    }
    const controller = new AbortController();
    if (transfers.current.has(id)) return;
    transfers.current.set(id, controller);
    update(id, { state: "active", error: undefined, progress: undefined });
    try {
      await transferFile({
        file,
        contentType,
        patientId,
        csrf,
        existingUpload: declared,
        onDeclared: (upload) => update(id, { declared: upload }),
        onProgress: (progress) => update(id, { progress }),
        signal: controller.signal,
      });
      if (controller.signal.aborted) return;
      update(id, { state: "uploaded" });
      onUploaded();
    } catch (error) {
      if (controller.signal.aborted) return;
      update(id, {
        state: "paused",
        error:
          error instanceof ApiError
            ? error
            : new ApiError(
                0,
                "Connection interrupted. Retry to resume the upload.",
              ),
      });
    } finally {
      transfers.current.delete(id);
    }
  }

  function add(selected: File[], replaces?: string) {
    const incoming = selected.map<FileUpload>((file) => ({
      id: crypto.randomUUID(),
      file,
      replaces,
      state: "active",
    }));
    setFiles((previous) => [...previous, ...incoming]);
    for (const entry of incoming) void start(entry);
  }

  function remove(id: string) {
    transfers.current.get(id)?.abort();
    setFiles((previous) => previous.filter((entry) => entry.id !== id));
  }

  function keepAsAdditions(latestIds: Set<string>) {
    setFiles((previous) =>
      previous.map((entry) =>
        entry.replaces && !latestIds.has(entry.replaces)
          ? { ...entry, replaces: undefined }
          : entry,
      ),
    );
  }

  return { files, add, remove, retry: start, keepAsAdditions };
}

export function FileUploadRow({
  entry,
  replacement,
  onRetry,
  onRemove,
}: {
  entry: FileUpload;
  replacement?: string;
  onRetry: () => void;
  onRemove?: () => void;
}) {
  const { contentType } = describeFile(entry.file);
  const kind = contentType?.startsWith("image/") ? "Photo" : "Video";
  return (
    <li className="grid justify-items-start gap-2 rounded-lg bg-slate-50 p-3">
      <p className="break-all font-medium">{entry.file.name}</p>
      {replacement && <p>Replacing {replacement} in this amendment.</p>}
      {entry.state === "active" && (
        <p role="status">
          {entry.progress
            ? `Uploading ${kind.toLowerCase()}: ${Math.round((100 * entry.progress.accepted) / entry.progress.total)}% sent`
            : `Starting ${kind.toLowerCase()} upload…`}
        </p>
      )}
      {entry.state === "uploaded" && (
        <p role="status">{kind} uploaded. Processing may still be pending.</p>
      )}
      <ErrorNotice error={entry.error} />
      {entry.state === "paused" && (
        <>
          <p role="status">
            {entry.declared ? "Upload paused." : "Couldn’t start this upload."}
          </p>
          <Button variant="secondary" onClick={onRetry}>
            Retry upload
          </Button>
        </>
      )}
      {onRemove && (
        <Button variant="secondary" onClick={onRemove}>
          {replacement ? "Undo replacement" : `Remove ${entry.file.name}`}
        </Button>
      )}
    </li>
  );
}

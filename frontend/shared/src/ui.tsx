import {
  MutationCache,
  QueryCache,
  QueryClient,
  QueryClientProvider,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { useEffect, useState } from "react";
import type { ButtonHTMLAttributes, FormEvent, ReactNode } from "react";
import { api, ApiError } from "./api";
import type { Attachment, Role, Session } from "./api";

const sessionKey = ["session"];

export function AppRoot({ children }: { children: ReactNode }) {
  const [client] = useState(() => {
    function onError(error: Error) {
      if (error instanceof ApiError && error.status === 401)
        client.setQueryData(sessionKey, null);
    }

    const client: QueryClient = new QueryClient({
      queryCache: new QueryCache({ onError }),
      mutationCache: new MutationCache({ onError }),
      defaultOptions: { queries: { retry: false, refetchOnWindowFocus: true } },
    });
    return client;
  });

  return <QueryClientProvider client={client}>{children}</QueryClientProvider>;
}

export function Button({
  variant = "primary",
  className = "",
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "secondary";
}) {
  const tone =
    variant === "primary"
      ? "bg-teal-800 text-white hover:bg-teal-900"
      : "border border-slate-400 bg-white hover:bg-slate-100";
  return (
    <button
      type="button"
      className={`rounded-lg px-4 py-2 font-semibold disabled:opacity-55 ${tone} ${className}`}
      {...props}
    />
  );
}

export function Panel({
  children,
  className = "",
}: {
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`rounded-xl border border-slate-200 bg-white p-5 shadow-sm ${className}`}
    >
      {children}
    </section>
  );
}

export function ErrorNotice({ error }: { error: unknown }) {
  if (!error) return null;
  const message =
    error instanceof ApiError
      ? error.message
      : "Could not connect. Check your connection and try again.";
  return (
    <p role="alert" className="rounded-lg bg-red-50 p-3 text-sm text-red-900">
      {message}
    </p>
  );
}

export function Shell({
  role,
  children,
}: {
  role: Role;
  children: (session: Session) => ReactNode;
}) {
  const client = useQueryClient();
  const sessionQuery = useQuery({ queryKey: sessionKey, queryFn: api.session });
  const session = sessionQuery.data;
  const logout = useMutation({
    mutationFn: (csrf: string) => api.logout(csrf),
    onSuccess: () => client.setQueryData(sessionKey, null),
  });

  useEffect(() => {
    if (session === null) {
      client.removeQueries({
        predicate: (query) => query.queryKey[0] !== sessionKey[0],
      });
      client.getMutationCache().clear();
    }
  }, [session, client]);

  const title = role === "provider" ? "Provider" : "Triage";

  return (
    <>
      <header className="border-b border-slate-200 bg-white">
        <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-3 px-4 py-4 sm:px-6">
          <h1 className="text-xl font-bold text-teal-900">
            Tendr{" "}
            <span className="ml-1 font-medium text-slate-600">{title}</span>
          </h1>
          {session && (
            <div className="flex items-center gap-3">
              <span>{session.user.username}</span>
              <Button
                variant="secondary"
                onClick={() => logout.mutate(session.csrfToken)}
                disabled={logout.isPending}
              >
                Sign out
              </Button>
            </div>
          )}
        </div>
      </header>
      <main className="mx-auto grid max-w-6xl gap-4 px-4 py-6 sm:px-6">
        <ErrorNotice error={logout.error} />
        {sessionQuery.isPending ? (
          <p role="status">Checking your session…</p>
        ) : session === undefined ? (
          <>
            <ErrorNotice error={sessionQuery.error} />
            <Button
              className="justify-self-start"
              onClick={() => void sessionQuery.refetch()}
            >
              Retry
            </Button>
          </>
        ) : session === null ? (
          <Credentials key="login" />
        ) : session.user.role !== role ? (
          <p role="alert">
            This account does not have access to the {title.toLowerCase()} app.
            Sign out to switch accounts.
          </p>
        ) : session.setupRequired ? (
          <Credentials key={session.user.id} session={session} />
        ) : (
          children(session)
        )}
      </main>
    </>
  );
}

function Credentials({ session }: { session?: Session }) {
  const client = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const health = useQuery({
    queryKey: ["health"],
    queryFn: api.health,
    enabled: !session,
  });
  const authenticate = useMutation({
    mutationFn: () =>
      session
        ? api.setPassword(password, session.csrfToken)
        : api.login({ username, password }),
    onSuccess: (next) => client.setQueryData(sessionKey, next),
  });

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    authenticate.mutate();
  }

  return (
    <Panel className="w-full max-w-md justify-self-center">
      <form onSubmit={submit} className="grid gap-4">
        <h2 className="text-xl font-semibold">
          {session ? "Set a permanent password" : "Sign in"}
        </h2>
        {session && <p>Use at least 12 characters for your new password.</p>}
        {!session && (
          <label>
            Username
            <input
              autoComplete="username"
              maxLength={100}
              required
              value={username}
              onChange={(event) => setUsername(event.target.value)}
            />
          </label>
        )}
        <label>
          {session ? "New password" : "Password"}
          <input
            type="password"
            autoComplete={session ? "new-password" : "current-password"}
            minLength={session ? 12 : undefined}
            maxLength={256}
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {health.isError && (
          <p role="status">The Tendr API may be unavailable.</p>
        )}
        <ErrorNotice error={authenticate.error} />
        <Button type="submit" disabled={authenticate.isPending}>
          {session ? "Set password" : "Sign in"}
        </Button>
      </form>
    </Panel>
  );
}

export function useLiveUpdates(scope: "triage") {
  const client = useQueryClient();
  const [state, setState] = useState<"connecting" | "live" | "paused">(
    "connecting",
  );

  useEffect(() => {
    const events = new EventSource("/api/events");
    async function onInvalidate() {
      setState("live");
      await client.cancelQueries({ queryKey: [scope] });
      void client.invalidateQueries({ queryKey: [scope] });
    }
    events.addEventListener("open", onInvalidate);
    events.addEventListener("invalidate", onInvalidate);
    events.addEventListener("paused", () => setState("paused"));
    events.addEventListener("error", () => {
      setState("paused");
      void client.invalidateQueries({ queryKey: sessionKey });
    });
    return () => events.close();
  }, [client, scope]);

  return state;
}

export function LiveStatus({
  state,
}: {
  state: ReturnType<typeof useLiveUpdates>;
}) {
  return (
    <p
      role="status"
      className={`text-sm ${state === "paused" ? "font-semibold text-amber-800" : "text-slate-600"}`}
    >
      {state === "live"
        ? "Live updates connected"
        : state === "paused"
          ? "Live updates paused"
          : "Connecting live updates…"}
    </p>
  );
}

export function Media({ attachment }: { attachment: Attachment }) {
  const playback = useMutation({
    mutationFn: () => api.playback(attachment.id),
  });
  const isImage = attachment.kind === "image";
  return (
    <div className="grid justify-items-start gap-2 rounded-lg border border-slate-200 p-3">
      <p className="break-all font-medium">
        {attachment.filename}{" "}
        <span className="font-normal text-slate-600">
          · {attachment.status}
        </span>
      </p>
      {attachment.status === "ready" && (
        <>
          <Button
            variant="secondary"
            disabled={playback.isPending}
            onClick={() => playback.mutate()}
          >
            {isImage ? "View photo" : "Play video"}
          </Button>
          {playback.data &&
            (isImage ? (
              <img
                alt={`Photo: ${attachment.filename}`}
                className="max-h-80 max-w-full object-contain"
                src={playback.data.url}
              />
            ) : (
              <video
                key={playback.data.url}
                aria-label={`Video: ${attachment.filename}`}
                className="max-h-80 max-w-full"
                src={playback.data.url}
                controls
                autoPlay
                playsInline
              />
            ))}
          <ErrorNotice error={playback.error} />
        </>
      )}
    </div>
  );
}

import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { AppRoot, Shell } from "@tendr/shared/ui";
import "@tendr/shared/styles.css";
import { Triage } from "./triage";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppRoot>
      <Shell role="triager">
        {(session) => <Triage key={session.user.id} session={session} />}
      </Shell>
    </AppRoot>
  </StrictMode>,
);

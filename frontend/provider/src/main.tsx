import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import { AppRoot, Shell } from "@tendr/shared/ui";
import "@tendr/shared/styles.css";
import { Provider } from "./provider";

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <AppRoot>
      <Shell role="provider">
        {(session) => <Provider key={session.user.id} session={session} />}
      </Shell>
    </AppRoot>
  </StrictMode>,
);

import { createRoot } from "react-dom/client";
import { App } from "./App";
import { Unsubscribe } from "./CheckInEmail";

// A Check-in email's unsubscribe link opens /unsubscribe/<token>.
const unsubscribe = /^\/unsubscribe\/([^/]+)$/.exec(window.location.pathname);

createRoot(document.getElementById("root")!).render(unsubscribe ? <Unsubscribe token={unsubscribe[1]} /> : <App />);

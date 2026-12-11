import "@fontsource/space-grotesk/latin-400.css";
import "@fontsource/space-grotesk/latin-500.css";
import "@fontsource/space-grotesk/latin-700.css";
import "@fontsource/jetbrains-mono/latin-400.css";
import "@fontsource/jetbrains-mono/latin-500.css";
import "@fontsource/jetbrains-mono/latin-700.css";
import { createRoot } from "react-dom/client";
import { App } from "./App";
import { Unsubscribe } from "./CheckInEmail";
import "./styles.css";

// A Check-in email's unsubscribe link opens /unsubscribe/<token>.
const unsubscribe = /^\/unsubscribe\/([^/]+)$/.exec(window.location.pathname);

createRoot(document.getElementById("root")!).render(unsubscribe ? <Unsubscribe token={unsubscribe[1]} /> : <App />);
